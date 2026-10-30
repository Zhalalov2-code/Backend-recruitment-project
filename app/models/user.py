from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column
from datetime import datetime, timezone
from .base import Base

class User(Base):
    """
    Единая модель пользователя для всей системы.
    Подходит для всех типов пользователей (водители, сотрудники, менеджеры).
    """
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    # Основные данные для входа
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    firebase_uid: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    phone: Mapped[str] = mapped_column(String, nullable=True)
    # Kept for compatibility with the existing schema; passwords are managed by Firebase.
    hashed_password: Mapped[str] = mapped_column(String, nullable=False)

    # Персональные данные
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    
    # Роль (назначается системой или администратором, по умолчанию 'user')
    role: Mapped[str] = mapped_column(String, default="user", nullable=False)  # 'user', 'hr', 'admin'
    
    # Статус аккаунта
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
