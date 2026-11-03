import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .core.config import settings
from .core.database import (
    engine,
    migrate_firebase_auth_schema,
    migrate_application_schema,
    migrate_chat_schema,
    migrate_performance_indexes,
    SessionLocal,
)
from .core.websocket import ws_manager
from .core.security import decode_access_token
from .models import Base, User, ApplicationMessage, ApplicationChatRead  # noqa: F401
from .api.v1.router import api_router
from .services.application_service import purge_expired_cancelled

logger = logging.getLogger("portus.main")

Base.metadata.create_all(bind=engine)
migrate_firebase_auth_schema()
migrate_application_schema()
migrate_chat_schema()
migrate_performance_indexes()

PURGE_INTERVAL_SECONDS = 6 * 60 * 60  # every 6 hours


async def _purge_loop():
    while True:
        try:
            db = SessionLocal()
            try:
                deleted = purge_expired_cancelled(db, days=7)
                if deleted:
                    logger.info("Purged %s expired cancelled applications", deleted)
            finally:
                db.close()
        except Exception as exc:
            logger.warning("Scheduled purge failed: %s", exc)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_purge_loop())
    # Start Redis WS fanout listener even before first client connects
    try:
        ws_manager._ensure_redis_listener()
    except Exception as exc:
        logger.warning("WS Redis listener bootstrap failed: %s", exc)
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        if ws_manager._redis_task and not ws_manager._redis_task.done():
            ws_manager._redis_task.cancel()
            try:
                await ws_manager._redis_task
            except (asyncio.CancelledError, Exception):
                pass


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="API PORTUS: анкеты водителей, ВНЖ Литвы (MIGRIS)",
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# Файлы больше не отдаём публично через StaticFiles — только /api/v1/media
os.makedirs(settings.UPLOADS_DIR, exist_ok=True)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)
app.include_router(api_router, prefix="/api")


@app.get("/health", tags=["Система"])
@app.get("/api/health", tags=["Система"])
@app.get(f"{settings.API_V1_STR}/health", tags=["Система"])
def health_check():
    return {
        "status": "ok",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
    }


def _user_from_ws_token(token: str) -> User | None:
    subject = decode_access_token(token)
    if not subject:
        return None
    try:
        user_id = int(subject["sub"])
    except (KeyError, TypeError, ValueError):
        return None
    db = SessionLocal()
    try:
        return db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    finally:
        db.close()


@app.websocket("/ws")
@app.websocket(f"{settings.API_V1_STR}/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str = Query(...),
):
    """Подключение только с валидным JWT: /ws?token=..."""
    user = _user_from_ws_token(token)
    if not user:
        await websocket.close(code=4401)
        return

    await ws_manager.connect(websocket, user.id, user.role)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                ws_manager.refresh_presence(user.id)
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)
