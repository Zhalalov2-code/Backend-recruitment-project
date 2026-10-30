from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import json
import os

from .core.config import settings
from .core.database import engine, migrate_firebase_auth_schema
from .core.websocket import ws_manager
from .models import Base, User, Application
from .api.v1.router import api_router

# Создание таблиц при старте (User, Application)
Base.metadata.create_all(bind=engine)
migrate_firebase_auth_schema()

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Масштабируемый API для PORTUS: анкеты водителей, ВНЖ Литвы (MIGRIS) и единая авторизация",
    openapi_url=f"{settings.API_V1_STR}/openapi.json"
)

# Раздача загруженных медиафайлов (фото документов, подписи)
os.makedirs(settings.UPLOADS_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=settings.UPLOADS_DIR), name="uploads")

# CORS (поддержка запросов с внешних доменов, включая Netlify)
cors_origins = settings.CORS_ORIGINS
allow_origin_regex = None
if "*" in cors_origins:
    allow_origin_regex = r"https?://.*"
    cors_origins = []

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Подключение маршрутов API v1
app.include_router(api_router, prefix=settings.API_V1_STR)

# Обратная совместимость для эндпоинтов /api/...
app.include_router(api_router, prefix="/api")

@app.get("/health", tags=["Система"])
@app.get("/api/health", tags=["Система"])
@app.get(f"{settings.API_V1_STR}/health", tags=["Система"])
def health_check():
    return {
        "status": "ok",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION
    }

@app.websocket("/ws")
@app.websocket(f"{settings.API_V1_STR}/ws")
async def websocket_endpoint(websocket: WebSocket):
    """
    WebSocket-шлюз для мгновенных реал-тайм обновлений (новые заявки, смены статусов).
    """
    await ws_manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)
