import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, "..", ".env"))


def _read_secret_key() -> str:
    key = os.getenv("SECRET_KEY", "").strip()
    if key:
        return key
    # Только для локальной разработки. В Docker/проде ключ обязателен.
    if os.getenv("ALLOW_INSECURE_DEFAULTS", "").lower() in ("1", "true", "yes"):
        return "dev-only-insecure-secret-change-me"
    raise RuntimeError(
        "SECRET_KEY is not set. Add it to .env, or temporarily set "
        "ALLOW_INSECURE_DEFAULTS=true for local development."
    )


def _read_cors_origins() -> list[str]:
    raw = os.getenv("CORS_ORIGINS", "http://localhost:5173").strip()
    origins = [x.strip() for x in raw.split(",") if x.strip()]
    return origins or ["http://localhost:5173"]


class Settings:
    PROJECT_NAME: str = "PORTUS Logistics & Driver Recruitment"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    BASE_DIR = BASE_DIR
    DEFAULT_SQLITE_URL = f"sqlite:///{os.path.join(BASE_DIR, '..', 'portal.db')}"
    SQLALCHEMY_DATABASE_URL: str = os.getenv("DATABASE_URL", DEFAULT_SQLITE_URL)
    if SQLALCHEMY_DATABASE_URL.startswith("postgres://"):
        SQLALCHEMY_DATABASE_URL = SQLALCHEMY_DATABASE_URL.replace(
            "postgres://", "postgresql://", 1
        )

    UPLOADS_DIR: str = os.path.join(BASE_DIR, "..", "uploads")
    PDFS_DIR: str = os.path.join(BASE_DIR, "..", "generated_pdfs")

    SECRET_KEY: str = _read_secret_key()
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 7))
    )

    # Максимальный размер одного base64-файла (байты после декодирования)
    MAX_MEDIA_BYTES: int = int(os.getenv("MAX_MEDIA_BYTES", str(8 * 1024 * 1024)))
    CHAT_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "40"))

    FIREBASE_PROJECT_ID: str | None = os.getenv("FIREBASE_PROJECT_ID")
    FIREBASE_SERVICE_ACCOUNT_JSON: str | None = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")

    # Optional Redis for cross-worker WebSocket fanout + shared rate limits
    REDIS_URL: str | None = os.getenv("REDIS_URL") or None

    # Optional S3-compatible object storage (falls back to local disk)
    S3_ENDPOINT_URL: str | None = os.getenv("S3_ENDPOINT_URL") or None
    S3_ACCESS_KEY: str | None = os.getenv("S3_ACCESS_KEY") or None
    S3_SECRET_KEY: str | None = os.getenv("S3_SECRET_KEY") or None
    S3_BUCKET: str | None = os.getenv("S3_BUCKET") or None
    S3_REGION: str = os.getenv("S3_REGION", "eu-central-1")
    S3_PUBLIC_BASE_URL: str | None = os.getenv("S3_PUBLIC_BASE_URL") or None

    CORS_ORIGINS: list[str] = _read_cors_origins()

    # Public frontend URL (links inside notification emails)
    FRONTEND_URL: str = (os.getenv("FRONTEND_URL") or "http://localhost:5173").rstrip("/")

    # SMTP — if unset, chat email notifications are skipped (logged)
    SMTP_HOST: str | None = os.getenv("SMTP_HOST") or None
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str | None = os.getenv("SMTP_USER") or None
    SMTP_PASSWORD: str | None = os.getenv("SMTP_PASSWORD") or None
    SMTP_FROM: str | None = os.getenv("SMTP_FROM") or os.getenv("SMTP_USER") or None
    # Display name in the From header, e.g. "PORTUS" → PORTUS <info@...>
    SMTP_FROM_NAME: str | None = os.getenv("SMTP_FROM_NAME") or "PORTUS"
    SMTP_TLS: bool = os.getenv("SMTP_TLS", "true").lower() in ("1", "true", "yes")
    SMTP_SSL: bool = os.getenv("SMTP_SSL", "false").lower() in ("1", "true", "yes")

    # At most one offline-chat email per (recipient, application) within this window
    CHAT_EMAIL_THROTTLE_MINUTES: int = int(os.getenv("CHAT_EMAIL_THROTTLE_MINUTES", "15"))


settings = Settings()

os.makedirs(settings.UPLOADS_DIR, exist_ok=True)
os.makedirs(settings.PDFS_DIR, exist_ok=True)
