import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from ....core.database import get_db
from ....core.config import settings
from ....core.websocket import ws_manager
from ....schemas.user import (
    UserRegister, 
    UserLogin, 
    UserProfileUpdate, 
    UserProfileDetail,
    AdminUserUpdate
)
from ....models.user import User
from ....models.application import Application
from ....core.security import (
    create_access_token,
    get_current_subject,
    hash_password,
    verify_password,
)

router = APIRouter()

@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(data: UserRegister, db: Session = Depends(get_db)):
    """
    Единая регистрация для всех пользователей (водители, сотрудники, HR).
    Сохраняет пользователя в PostgreSQL с хешированием пароля.
    """
    # 1. Проверяем, существует ли уже пользователь с таким email
    existing_user = db.query(User).filter(User.email == data.email.lower().strip()).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Пользователь с email {data.email} уже зарегистрирован"
        )

    # 2. Создаем и сохраняем нового пользователя в PostgreSQL
    new_user = User(
        email=data.email.lower().strip(),
        phone=data.phone.strip() if data.phone else None,
        full_name=data.full_name.strip(),
        hashed_password=hash_password(data.password),
        role="user",
        is_active=True
    )
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    # Привязываем все ранее поданные анкеты с этого email к созданному пользователю
    db.query(Application).filter(
        func.lower(Application.email) == new_user.email.lower(),
        Application.user_id.is_(None)
    ).update({"user_id": new_user.id}, synchronize_session=False)
    db.commit()

    return {
        "success": True,
        "message": f"Пользователь {new_user.full_name} успешно зарегистрирован",
        "email": new_user.email,
        "id": new_user.id
    }

@router.post("/login")
def login(data: UserLogin, db: Session = Depends(get_db)):
    """
    Единый вход в систему по email или телефону.
    Проверяет пароль и возвращает JWT-токен.
    """
    login_val = data.login.lower().strip()
    
    # Поиск по email или по телефону
    user = db.query(User).filter(
        (User.email == login_val) | (User.phone == data.login.strip())
    ).first()

    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный логин (email/телефон) или пароль"
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Аккаунт уже не активный"
        )

    # Привязываем все ранее поданные анкеты с этого email к пользователю
    db.query(Application).filter(
        func.lower(Application.email) == user.email.lower(),
        Application.user_id.is_(None)
    ).update({"user_id": user.id}, synchronize_session=False)
    db.commit()

    token = create_access_token({
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "full_name": user.full_name
    })

    return {
        "access_token": token,
        "token_type": "bearer",
        "user_id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "message": "Успешный вход в систему"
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
    Обновление личных данных профиля (ФИО, телефон) и смена пароля.
    """
    try:
        user_id = int(subject["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный идентификатор в токене")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    # Обновление Email
    if data.email is not None:
        new_email = str(data.email).lower().strip()
        if new_email != user.email:
            existing = db.query(User).filter(User.email == new_email, User.id != user.id).first()
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Email {new_email} уже используется другим пользователем"
                )
            user.email = new_email
            # Обновляем email в связанных анкетах пользователя
            db.query(Application).filter(Application.user_id == user.id).update(
                {"email": new_email}, synchronize_session=False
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

    # Смена пароля
    if data.new_password:
        if not data.current_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Для смены пароля необходимо указать текущий пароль"
            )
        if not verify_password(data.current_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Неверный текущий пароль"
            )
        if len(data.new_password.strip()) < 6:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="Новый пароль должен содержать минимум 6 символов"
            )
        user.hashed_password = hash_password(data.new_password.strip())

    db.commit()
    db.refresh(user)

    # Генерируем обновленный JWT-токен, если изменились email или full_name
    new_token = create_access_token({
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "full_name": user.full_name
    })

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
            existing = db.query(User).filter(User.email == new_email, User.id != user.id).first()
            if existing:
                raise HTTPException(status_code=400, detail="Email уже занят другим аккаунтом")
            user.email = new_email
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
    if data.new_password:
        user.hashed_password = hash_password(data.new_password.strip())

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
