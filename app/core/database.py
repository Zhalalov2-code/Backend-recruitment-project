from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from .config import settings

is_sqlite = settings.SQLALCHEMY_DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}

engine = create_engine(
    settings.SQLALCHEMY_DATABASE_URL,
    connect_args=connect_args
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def migrate_firebase_auth_schema(bind=engine):
    """Add Firebase identity fields to databases created before Firebase auth."""
    inspector = inspect(bind)
    user_columns = {column["name"] for column in inspector.get_columns("users")}

    with bind.begin() as connection:
        add_column_if_missing = connection.dialect.name == "postgresql"
        if "firebase_uid" not in user_columns:
            suffix = " IF NOT EXISTS" if add_column_if_missing else ""
            connection.execute(
                text(f"ALTER TABLE users ADD COLUMN{suffix} firebase_uid VARCHAR(128)")
            )
        if "email_verified" not in user_columns:
            suffix = " IF NOT EXISTS" if add_column_if_missing else ""
            connection.execute(
                text(
                    "ALTER TABLE users ADD COLUMN"
                    f"{suffix} email_verified BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_firebase_uid "
                "ON users (firebase_uid)"
            )
        )


def get_db():
    """Dependency Injection для сессии базы данных в FastAPI"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
