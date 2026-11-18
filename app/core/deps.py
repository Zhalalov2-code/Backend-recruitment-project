"""
Простые зависимости авторизации.
Роль всегда читаем из БД — не доверяем только JWT.
"""
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .database import get_db
from .security import get_current_subject, decode_access_token
from ..models.user import User
from ..models.application import Application

optional_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    subject: dict = Depends(get_current_subject),
    db: Session = Depends(get_db),
) -> User:
    """Текущий пользователь из БД по JWT."""
    try:
        user_id = int(subject["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or disabled",
        )
    return user


def get_optional_user(
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
) -> User | None:
    """Пользователь, если токен есть и валиден. Иначе None."""
    if credentials is None:
        return None

    subject = decode_access_token(credentials.credentials)
    if not subject:
        return None

    try:
        user_id = int(subject["sub"])
    except (KeyError, TypeError, ValueError):
        return None

    return db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()


def resolve_user_from_token(db: Session, raw_token: str | None) -> User:
    """Load active user from a raw JWT string."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="A valid authorization token is required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not raw_token:
        raise unauthorized
    subject = decode_access_token(raw_token)
    if not subject:
        raise unauthorized
    try:
        user_id = int(subject["sub"])
    except (KeyError, TypeError, ValueError):
        raise unauthorized
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise unauthorized
    return user


def require_hr_or_admin(user: User = Depends(get_current_user)) -> User:
    """Только менеджер или admin."""
    if user.role not in ("hr", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access is limited to managers and administrators",
        )
    return user


def is_staff(user: User) -> bool:
    return user.role in ("hr", "admin")


def can_access_app(user: User, app: Application) -> bool:
    """Владелец анкеты или менеджер/admin."""
    if is_staff(user):
        return True
    return app.user_id is not None and app.user_id == user.id


def require_app_access(user: User, app: Application) -> None:
    if not can_access_app(user, app):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this application",
        )


CurrentUser = Annotated[User, Depends(get_current_user)]
StaffUser = Annotated[User, Depends(require_hr_or_admin)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
