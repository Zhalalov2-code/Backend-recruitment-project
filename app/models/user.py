from sqlalchemy import Column, String, Boolean, DateTime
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
    phone: Mapped[str] = mapped_column(String, nullable=True)
    hashed_password: Mapped[str] = mapped_column(String, nullable=False)

    # Персональные данные
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    
    # Роль (назначается системой или администратором, по умолчанию 'user')
    role: Mapped[str] = mapped_column(String, default="user", nullable=False)  # 'user', 'hr', 'admin'
    
    # Статус аккаунта
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
