import os
import secrets
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ....core.database import get_db
from ....core.config import settings
from ....core.firebase_auth import (
    FirebaseAuthUnavailable,
    FirebaseConfigurationError,
    InvalidFirebaseToken,
    delete_firebase_user,
    verify_firebase_id_token,
)
from ....core.websocket import ws_manager
from ....schemas.user import (
    FirebaseTokenExchange,
    UserProfileUpdate, 
    AdminUserUpdate
)
from ....models.user import User
from ....models.application import Application
from ....core.security import (
    create_access_token,
    get_current_subject,
    hash_password,
)

router = APIRouter()

@router.post("/register", status_code=status.HTTP_410_GONE)
def register():
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Регистрация выполняется через Firebase Authentication",
    )


@router.post("/login", status_code=status.HTTP_410_GONE)
def login():
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Вход выполняется через Firebase Authentication",
    )


@router.post("/firebase")
def firebase_token_exchange(data: FirebaseTokenExchange, db: Session = Depends(get_db)):
    try:
        claims = verify_firebase_id_token(data.id_token)
    except InvalidFirebaseToken:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или истекший Firebase ID token",
        ) from None
    except FirebaseConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except FirebaseAuthUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    if claims.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Сначала подтвердите адрес электронной почты в Firebase",
        )

    uid = claims.get("uid")
    email_claim = claims.get("email")
    if not isinstance(uid, str) or not uid or not isinstance(email_claim, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="В Firebase ID token отсутствуют обязательные данные пользователя",
        )

    email = email_claim.lower().strip()
    if "@" not in email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="В Firebase ID token указан некорректный адрес электронной почты",
        )

    user = db.query(User).filter(User.firebase_uid == uid).first()
    if user is None:
        email_user = db.query(User).filter(func.lower(User.email) == email).first()
        if email_user is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Этот email уже связан с другим аккаунтом",
            )
        name_claim = claims.get("name")
        full_name = data.full_name or (
            name_claim if isinstance(name_claim, str) else email.split("@", 1)[0]
        )
        full_name = full_name.strip() or email.split("@", 1)[0]
        phone_claim = claims.get("phone_number")
        phone = data.phone or (phone_claim if isinstance(phone_claim, str) else None)
        user = User(
            firebase_uid=uid,
            email=email,
            email_verified=True,
            phone=phone.strip() if phone else None,
            full_name=full_name,
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            role="user",
            is_active=True,
        )
        db.add(user)
    else:
        email_user = db.query(User).filter(
            func.lower(User.email) == email,
            User.id != user.id,
        ).first()
        if email_user is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Этот email уже связан с другим аккаунтом",
            )
        if user.email != email:
            user.email = email
            db.query(Application).filter(Application.user_id == user.id).update(
                {"email": email}, synchronize_session=False
            )
        user.email_verified = True

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Аккаунт уже не активный",
        )

    db.query(Application).filter(
        func.lower(Application.email) == email,
        Application.user_id.is_(None),
    ).update({"user_id": user.id}, synchronize_session=False)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_user = db.query(User).filter(User.firebase_uid == uid).first()
        if existing_user is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Не удалось создать аккаунт: email уже используется",
            ) from None
        user = existing_user

    db.refresh(user)
    token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name,
            "firebase_uid": uid,
            "email_verified": True,
        },
        expires_delta=timedelta(minutes=max(1, min(settings.ACCESS_TOKEN_EXPIRE_MINUTES, 60))),
    )

    return {
        "access_token": token,
        "token_type": "bearer",
        "user_id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "message": "Email подтвержден, вход выполнен",
    }

@router.get("/me")
def get_current_user_profile(
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Получение полного профиля текущего пользователя из базы данных PostgreSQL
    вместе со статистикой поданных заявок.
    """
    try:
        user_id = int(subject["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный идентификатор в токене")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    # Считаем заявки пользователя
    total_apps = db.query(Application).filter(Application.user_id == user.id).count()
    approved_apps = db.query(Application).filter(
        Application.user_id == user.id, 
        Application.status == "APPROVED"
    ).count()
    pending_apps = db.query(Application).filter(
        Application.user_id == user.id, 
        Application.status.in_(["NEW", "IN_REVIEW"])
    ).count()

    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone or "",
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "total_applications": total_apps,
        "approved_applications": approved_apps,
        "pending_applications": pending_apps,
    }

@router.put("/profile")
def update_profile(
    data: UserProfileUpdate,
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Обновление личных данных профиля (ФИО и телефон).
    """
    try:
        user_id = int(subject["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный идентификатор в токене")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    if data.email is not None and str(data.email).lower().strip() != user.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Смена email выполняется через Firebase с повторным подтверждением",
        )

    # Обновление ФИО
    if data.full_name is not None:
        trimmed_name = data.full_name.strip()
        if not trimmed_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Имя не может быть пустым")
        user.full_name = trimmed_name

    # Обновление телефона
    if data.phone is not None:
        user.phone = data.phone.strip()

    db.commit()
    db.refresh(user)

    new_token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name,
            "firebase_uid": user.firebase_uid,
            "email_verified": user.email_verified,
        },
        expires_delta=timedelta(minutes=max(1, min(settings.ACCESS_TOKEN_EXPIRE_MINUTES, 60))),
    )

    return {
        "success": True,
        "message": "Данные профиля успешно сохранены",
        "access_token": new_token,
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "phone": user.phone or "",
            "role": user.role,
        }
    }

@router.delete("/profile")
@router.delete("/me")
async def delete_profile(
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Удаление собственного аккаунта и всех персональных данных пользователя (GDPR).
    Удаляет пользователя, связанные анкеты, загруженные дипломы и сгенерированные PDF.
    """
    try:
        user_id = int(subject["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный идентификатор в токене")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    if not user.firebase_uid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Аккаунт не связан с Firebase Authentication",
        )

    try:
        delete_firebase_user(user.firebase_uid)
    except FirebaseConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except FirebaseAuthUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    # Находим все заявки пользователя
    apps = db.query(Application).filter(
        (Application.user_id == user.id) | (func.lower(Application.email) == user.email.lower())
    ).all()

    # Удаляем сгенерированные файлы PDF и файлы дипломов
    for app in apps:
        if os.path.exists(settings.PDFS_DIR):
            for f in os.listdir(settings.PDFS_DIR):
                if f.startswith(f"Declaration_48_countries_app_{app.id}_") or f.startswith(f"Dossier_MIGRIS_app_{app.id}_"):
                    try:
                        os.remove(os.path.join(settings.PDFS_DIR, f))
                    except OSError:
                        pass

        if app.diploma_file_path and os.path.exists(app.diploma_file_path):
            try:
                os.remove(app.diploma_file_path)
            except OSError:
                pass

        # Оповещаем WebSocket об удалении заявки
        await ws_manager.broadcast({
            "type": "APPLICATION_DELETED",
            "data": {
                "id": app.id,
                "user_id": user.id,
            }
        })
        db.delete(app)

    db.delete(user)
    db.commit()

    return {
        "success": True,
        "message": "Ваш аккаунт и все персональные данные успешно удалены из системы"
    }

@router.put("/users/{target_id}")
def admin_update_user(
    target_id: int,
    data: AdminUserUpdate,
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Обновление профиля любого пользователя администратором.
    """
    current_role = subject.get("role", "user")
    if current_role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор может изменять других пользователей")

    user = db.query(User).filter(User.id == target_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    if data.full_name is not None:
        user.full_name = data.full_name.strip()
    if data.phone is not None:
        user.phone = data.phone.strip()
    if data.email is not None:
        new_email = str(data.email).lower().strip()
        if new_email != user.email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Смена email выполняется через Firebase с повторным подтверждением",
            )
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": f"Пользователь #{user.id} успешно обновлен",
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "phone": user.phone or "",
            "role": user.role,
            "is_active": user.is_active
        }
    }

@router.delete("/users/{target_id}")
async def admin_delete_user(
    target_id: int,
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Удаление любого пользователя администратором.
    """
    current_role = subject.get("role", "user")
    current_user_id = int(subject.get("sub", 0))
    if current_role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор может удалять пользователей")
    if current_user_id == target_id:
        raise HTTPException(status_code=400, detail="Для удаления своего профиля используйте DELETE /profile")

    user = db.query(User).filter(User.id == target_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    # Удаляем заявки и файлы пользователя
    apps = db.query(Application).filter(Application.user_id == user.id).all()
    for app in apps:
        if os.path.exists(settings.PDFS_DIR):
            for f in os.listdir(settings.PDFS_DIR):
                if f.startswith(f"Declaration_48_countries_app_{app.id}_") or f.startswith(f"Dossier_MIGRIS_app_{app.id}_"):
                    try:
                        os.remove(os.path.join(settings.PDFS_DIR, f))
                    except OSError:
                        pass

        await ws_manager.broadcast({
            "type": "APPLICATION_DELETED",
            "data": {
                "id": app.id,
                "user_id": user.id,
            }
        })
        db.delete(app)

    db.delete(user)
    db.commit()

    return {"success": True, "message": f"Пользователь #{target_id} и его данные успешно удалены"}
