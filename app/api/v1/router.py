from fastapi import APIRouter
from .endpoints import auth, applications, countries, media, chat

api_router = APIRouter()

api_router.include_router(auth.router, prefix="/auth", tags=["Аутентификация"])
api_router.include_router(applications.router, prefix="/applications", tags=["Анкеты водителей"])
api_router.include_router(chat.router, prefix="/chat", tags=["Чат по заявкам"])
api_router.include_router(countries.router, prefix="/countries", tags=["Справочники"])
api_router.include_router(media.router, tags=["Медиафайлы"])
