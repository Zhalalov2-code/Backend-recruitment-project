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
    backfill_tracking_numbers,
    SessionLocal,
)
from .core.websocket import ws_manager
from .core.security import decode_access_token
from .models import Base, User, ApplicationMessage, ApplicationChatRead  # noqa: F401
from .models.application import Application
from .api.v1.router import api_router
from .services.application_service import purge_expired_cancelled

logger = logging.getLogger("portus.main")

Base.metadata.create_all(bind=engine)
migrate_firebase_auth_schema()
migrate_application_schema()
migrate_chat_schema()
migrate_performance_indexes()
backfill_tracking_numbers()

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
        await ws_manager.close()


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


async def _handle_ws_chat_typing(user_id: int, payload: dict) -> None:
    """Rate-limit → ACL → dedupe → fan out ephemeral CHAT_TYPING."""
    from .core.deps import can_access_app
    from .services import chat_service

    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    try:
        application_id = int(data.get("application_id"))
    except (TypeError, ValueError):
        return
    is_typing = bool(data.get("is_typing", True))

    # Before DB: stop floods / rotating application_id probes
    if not chat_service.allow_typing_request(user_id):
        return

    db = SessionLocal()
    try:
        app = db.query(Application).filter(Application.id == application_id).first()
        user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
        if not app or not user or not can_access_app(user, app):
            return
        if not chat_service.should_fanout_typing(user_id, application_id, is_typing):
            return
        event = chat_service.ws_chat_typing(
            application_id=application_id,
            user_id=user_id,
            is_typing=is_typing,
            app_user_id=app.user_id,
        )
        await ws_manager.notify_application_parties(
            event,
            app_user_id=app.user_id,
        )
    finally:
        db.close()


async def _clear_ws_typing_on_disconnect(user_id: int) -> None:
    """Tell peers the user stopped typing when their socket drops."""
    from .services import chat_service

    app_ids = chat_service.pop_active_typing_apps(user_id)
    if not app_ids:
        return
    db = SessionLocal()
    try:
        apps = (
            db.query(Application)
            .filter(Application.id.in_(app_ids))
            .all()
        )
        by_id = {a.id: a for a in apps}
        for app_id in app_ids:
            app = by_id.get(app_id)
            if not app:
                continue
            event = chat_service.ws_chat_typing(
                application_id=app_id,
                user_id=user_id,
                is_typing=False,
                app_user_id=app.user_id,
            )
            await ws_manager.notify_application_parties(
                event,
                app_user_id=app.user_id,
            )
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

    user_id = int(user.id)
    user_role = user.role
    await ws_manager.connect(websocket, user_id, user_role)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                ws_manager.refresh_presence(user_id)
                await websocket.send_text(json.dumps({"type": "pong"}))
                continue
            try:
                payload = json.loads(data)
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("type") == "CHAT_TYPING":
                await _handle_ws_chat_typing(user_id, payload)
    except WebSocketDisconnect:
        try:
            await _clear_ws_typing_on_disconnect(user_id)
        finally:
            ws_manager.disconnect(websocket)
    except Exception:
        try:
            await _clear_ws_typing_on_disconnect(user_id)
        finally:
            ws_manager.disconnect(websocket)
