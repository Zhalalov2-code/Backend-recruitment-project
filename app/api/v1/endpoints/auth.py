import logging
import secrets
from datetime import timedelta
from typing import Any, List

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
from ....models.message import ApplicationChatRead, ApplicationMessage
from ....core.security import (
    create_access_token,
    get_current_subject,
    hash_password,
)
from ....core.deps import CurrentUser
from ....services.application_service import hard_delete_application

logger = logging.getLogger("portus.auth")

router = APIRouter()


async def _purge_user_account(db: Session, user: User, apps: List[Application]) -> None:
    """
    Hard-delete applications (messages, read cursors, uploads/PDFs), then the user row.
    Caller should delete Firebase only AFTER this commits successfully.
    """
    for app in list(apps):
        await ws_manager.broadcast(
            {
                "type": "APPLICATION_DELETED",
                "data": {
                    "id": app.id,
                    "user_id": user.id,
                },
            }
        )
        hard_delete_application(db, app)

    # Messages sent on other users' threads + own read cursors (belt-and-suspenders
    # if DB FK CASCADE not yet migrated)
    db.query(ApplicationMessage).filter(
        ApplicationMessage.sender_id == user.id
    ).delete(synchronize_session=False)
    db.query(ApplicationChatRead).filter(
        ApplicationChatRead.user_id == user.id
    ).delete(synchronize_session=False)
    db.query(ApplicationChatRead).filter(
        ApplicationChatRead.peer_user_id == user.id
    ).update({ApplicationChatRead.peer_user_id: None}, synchronize_session=False)

    db.delete(user)
    db.commit()


def _delete_firebase_after_db(firebase_uid: str | None) -> None:
    if not firebase_uid:
        return
    try:
        delete_firebase_user(firebase_uid)
    except (FirebaseConfigurationError, FirebaseAuthUnavailable) as exc:
        logger.warning(
            "Firebase user delete after DB purge failed uid=%s: %s",
            firebase_uid,
            exc,
        )
    except Exception as exc:
        logger.warning(
            "Firebase user delete after DB purge failed uid=%s: %s",
            firebase_uid,
            exc,
        )

@router.post("/register", status_code=status.HTTP_410_GONE)
def register():
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Registration is handled by Firebase Authentication",
    )


@router.post("/login", status_code=status.HTTP_410_GONE)
def login():
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Sign-in is handled by Firebase Authentication",
    )


@router.post("/firebase")
def firebase_token_exchange(data: FirebaseTokenExchange, db: Session = Depends(get_db)):
    try:
        claims = verify_firebase_id_token(data.id_token)
    except InvalidFirebaseToken:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Firebase ID token",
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
            detail="Please verify your email address in Firebase first",
        )

    uid = claims.get("uid")
    email_claim = claims.get("email")
    if not isinstance(uid, str) or not uid or not isinstance(email_claim, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firebase ID token is missing required user data",
        )

    email = email_claim.lower().strip()
    if "@" not in email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firebase ID token contains an invalid email address",
        )

    user = db.query(User).filter(User.firebase_uid == uid).first()
    if user is None:
        email_user = db.query(User).filter(func.lower(User.email) == email).first()
        if email_user is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email is already linked to another account",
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
                detail="This email is already linked to another account",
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
            detail="This account is inactive",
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
                detail="Could not create account: email is already in use",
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
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user id in token")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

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
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user id in token")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if data.email is not None and str(data.email).lower().strip() != user.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email changes must be done in Firebase with re-verification",
        )

    # Обновление ФИО
    if data.full_name is not None:
        trimmed_name = data.full_name.strip()
        if not trimmed_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name cannot be empty")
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
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user id in token")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if not user.firebase_uid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account is not linked to Firebase Authentication",
        )

    firebase_uid = user.firebase_uid
    apps = db.query(Application).filter(
        (Application.user_id == user.id) | (func.lower(Application.email) == user.email.lower())
    ).all()

    await _purge_user_account(db, user, apps)
    # Firebase only after successful DB commit (log failures; do not roll back GDPR wipe)
    _delete_firebase_after_db(firebase_uid)

    return {
        "success": True,
        "message": "Ваш аккаунт и все персональные данные успешно удалены из системы"
    }

@router.put("/users/{target_id}")
def admin_update_user(
    target_id: int,
    data: AdminUserUpdate,
    admin: CurrentUser,
    db: Session = Depends(get_db)
):
    """
    Обновление профиля любого пользователя администратором.
    """
    if admin.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an administrator can update other users")

    user = db.query(User).filter(User.id == target_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if data.full_name is not None:
        user.full_name = data.full_name.strip()
    if data.phone is not None:
        user.phone = data.phone.strip()
    if data.email is not None:
        new_email = str(data.email).lower().strip()
        if new_email != user.email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email changes must be done in Firebase with re-verification",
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
    admin: CurrentUser,
    db: Session = Depends(get_db)
):
    """
    Удаление любого пользователя администратором.
    """
    if admin.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an administrator can delete users")
    if admin.id == target_id:
        raise HTTPException(status_code=400, detail="To delete your own profile, use DELETE /profile")

    user = db.query(User).filter(User.id == target_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    firebase_uid = user.firebase_uid
    apps = db.query(Application).filter(Application.user_id == user.id).all()

    await _purge_user_account(db, user, apps)
    _delete_firebase_after_db(firebase_uid)

    return {"success": True, "message": f"Пользователь #{target_id} и его данные успешно удалены"}
