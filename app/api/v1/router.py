from fastapi import APIRouter
from .endpoints import auth, applications, countries

api_router = APIRouter()

# Подключение маршрутов v1
api_router.include_router(auth.router, prefix="/auth", tags=["Аутентификация"])
api_router.include_router(applications.router, prefix="/applications", tags=["Анкеты водителей"])
api_router.include_router(countries.router, prefix="/countries", tags=["Справочники"])
