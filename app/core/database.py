from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from .config import settings

is_sqlite = settings.SQLALCHEMY_DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}

# Sized for ~2 uvicorn workers; pool_pre_ping avoids stale connections after DB restart.
_engine_kwargs: dict = {"connect_args": connect_args}
if not is_sqlite:
    _engine_kwargs.update(
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_recycle=1800,
    )

engine = create_engine(settings.SQLALCHEMY_DATABASE_URL, **_engine_kwargs)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def _add_column_if_missing(connection, table: str, column: str, ddl_type: str, columns: set[str]) -> None:
    if column in columns:
        return
    suffix = " IF NOT EXISTS" if connection.dialect.name == "postgresql" else ""
    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN{suffix} {column} {ddl_type}"))


def migrate_firebase_auth_schema(bind=engine):
    """Add Firebase identity fields to databases created before Firebase auth."""
    inspector = inspect(bind)
    user_columns = {column["name"] for column in inspector.get_columns("users")}

    with bind.begin() as connection:
        _add_column_if_missing(connection, "users", "firebase_uid", "VARCHAR(128)", user_columns)
        _add_column_if_missing(
            connection,
            "users",
            "email_verified",
            "BOOLEAN NOT NULL DEFAULT FALSE",
            user_columns,
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_firebase_uid "
                "ON users (firebase_uid)"
            )
        )


def migrate_application_schema(bind=engine):
    """Add residence-permit / tracking fields to older application tables."""
    inspector = inspect(bind)
    if "applications" not in inspector.get_table_names():
        return

    app_columns = {column["name"] for column in inspector.get_columns("applications")}
    with bind.begin() as connection:
        _add_column_if_missing(connection, "applications", "residence_permit_pdf", "TEXT", app_columns)
        _add_column_if_missing(connection, "applications", "residence_permit_message", "TEXT", app_columns)
        _add_column_if_missing(
            connection,
            "applications",
            "residence_permit_issued_at",
            "TIMESTAMP",
            app_columns,
        )
        _add_column_if_missing(
            connection,
            "applications",
            "tracking_number",
            "VARCHAR(32)",
            app_columns,
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_applications_tracking_number "
                "ON applications (tracking_number)"
            )
        )


def backfill_tracking_numbers(bind=engine):
    """Assign PRT-###### codes to existing applications that lack a tracking number."""
    from ..models.application import Application
    from ..services.tracking import format_legacy_tracking

    Session = sessionmaker(bind=bind)
    db = Session()
    try:
        missing = (
            db.query(Application)
            .filter(
                (Application.tracking_number.is_(None))
                | (Application.tracking_number == "")
            )
            .all()
        )
        if not missing:
            return
        for app in missing:
            app.tracking_number = format_legacy_tracking(app.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def migrate_chat_schema(bind=engine):
    """Ensure chat message columns / read-cursors exist on older DBs."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    with bind.begin() as connection:
        if "application_messages" in tables:
            cols = {c["name"] for c in inspector.get_columns("application_messages")}
            _add_column_if_missing(connection, "application_messages", "attachment_size", "INTEGER", cols)
            _add_column_if_missing(connection, "application_messages", "deleted_at", "TIMESTAMP", cols)
            _add_column_if_missing(connection, "application_messages", "updated_at", "TIMESTAMP", cols)
            # Existing DBs may lack ON DELETE CASCADE on sender_id (user delete IntegrityError)
            if connection.dialect.name == "postgresql":
                delete_rule = connection.execute(
                    text(
                        "SELECT rc.delete_rule "
                        "FROM information_schema.referential_constraints rc "
                        "JOIN information_schema.key_column_usage kcu "
                        "  ON rc.constraint_name = kcu.constraint_name "
                        " AND rc.constraint_schema = kcu.constraint_schema "
                        "WHERE kcu.table_name = 'application_messages' "
                        "  AND kcu.column_name = 'sender_id' "
                        "LIMIT 1"
                    )
                ).scalar()
                if delete_rule != "CASCADE":
                    connection.execute(
                        text(
                            "ALTER TABLE application_messages "
                            "DROP CONSTRAINT IF EXISTS application_messages_sender_id_fkey"
                        )
                    )
                    connection.execute(
                        text(
                            "ALTER TABLE application_messages "
                            "ADD CONSTRAINT application_messages_sender_id_fkey "
                            "FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE"
                        )
                    )

        # create_all handles new tables; index uniqueness for reads if table already existed without constraint
        if "application_chat_reads" in tables:
            cols = {c["name"] for c in inspector.get_columns("application_chat_reads")}
            _add_column_if_missing(
                connection, "application_chat_reads", "peer_user_id", "INTEGER", cols
            )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_read_app_user "
                    "ON application_chat_reads (application_id, user_id)"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_application_chat_reads_peer_user_id "
                    "ON application_chat_reads (peer_user_id)"
                )
            )


def migrate_performance_indexes(bind=engine):
    """Hot-path indexes for applications list / chat unread queries."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    with bind.begin() as connection:
        if "applications" in tables:
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_applications_user_id "
                    "ON applications (user_id)"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_applications_status_cancelled "
                    "ON applications (status, cancelled_at)"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_applications_created_at "
                    "ON applications (created_at DESC)"
                )
            )
            # Expression index helps claim-by-email linking (Postgres); SQLite ignores IF NOT EXISTS expr indexes differently
            if connection.dialect.name == "postgresql":
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_applications_email_lower "
                        "ON applications (LOWER(email))"
                    )
                )

        if "application_messages" in tables:
            if connection.dialect.name == "postgresql":
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_messages_app_active_id "
                        "ON application_messages (application_id, id DESC) "
                        "WHERE deleted_at IS NULL"
                    )
                )
            else:
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_messages_app_id_id "
                        "ON application_messages (application_id, id)"
                    )
                )


def get_db():
    """Dependency Injection для сессии базы данных в FastAPI"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
