import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, "..", ".env"))

class Settings:
    PROJECT_NAME: str = "PORTUS Logistics & Driver Recruitment"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    # База данных
    BASE_DIR = BASE_DIR
    DEFAULT_SQLITE_URL = f"sqlite:///{os.path.join(BASE_DIR, '..', 'portal.db')}"
    SQLALCHEMY_DATABASE_URL: str = os.getenv("DATABASE_URL", DEFAULT_SQLITE_URL)
    if SQLALCHEMY_DATABASE_URL.startswith("postgres://"):
        SQLALCHEMY_DATABASE_URL = SQLALCHEMY_DATABASE_URL.replace("postgres://", "postgresql://", 1)

    # Директории для файлов
    UPLOADS_DIR: str = os.path.join(BASE_DIR, "..", "uploads")
    PDFS_DIR: str = os.path.join(BASE_DIR, "..", "generated_pdfs")

    # Секретный ключ для JWT токенов
    SECRET_KEY: str = os.getenv("SECRET_KEY", "super-secret-key-change-in-production")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 7)))

    # Firebase Authentication
    FIREBASE_PROJECT_ID: str | None = os.getenv("FIREBASE_PROJECT_ID")
    FIREBASE_SERVICE_ACCOUNT_JSON: str | None = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")

    # CORS настройки
    CORS_ORIGINS: list[str] = [x.strip() for x in os.getenv("CORS_ORIGINS", "*").split(",") if x.strip()]

settings = Settings()

# Создаем папки если их нет
os.makedirs(settings.UPLOADS_DIR, exist_ok=True)
os.makedirs(settings.PDFS_DIR, exist_ok=True)
