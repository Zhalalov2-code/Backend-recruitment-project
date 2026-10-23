import os
import re
import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Any
from fastapi import APIRouter, Depends, status, HTTPException, Body
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ....core.database import get_db
from ....core.security import get_current_subject, get_optional_current_subject
from ....core.websocket import ws_manager
from ....core.config import settings
from ....models.application import Application
from ....models.user import User
from ....schemas.application import ApplicationCreate, ApplicationResponse, ApplicationUpdate
from ....services.pdf_service import generate_lithuania_declaration_pdf, generate_dossier_pdf
from ....services.storage_service import save_application_media, delete_application_files

router = APIRouter()

@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_application(
    data: ApplicationCreate,
    db: Session = Depends(get_db),
    subject: Optional[dict[str, Any]] = Depends(get_optional_current_subject)
):
    """
    Подача и сохранение анкеты водителя на получение ВНЖ в PostgreSQL.
    Если пользователь авторизован, автоматически привязывает анкету к его аккаунту.
    """
    # Простая проверка обязательных полей перед сохранением
    if not data.full_name or len(data.full_name.strip()) < 2:
        raise HTTPException(status_code=400, detail="Укажите фамилию и имя заявителя")
    if not data.phone or len(data.phone.strip()) < 5:
        raise HTTPException(status_code=400, detail="Укажите контактный номер телефона")
    if not data.signature_data or len(data.signature_data.strip()) < 50:
        raise HTTPException(status_code=400, detail="Анкета не может быть отправлена без цифровой подписи")

    email_clean = data.email.lower().strip()
    user_id = None
    if subject and "sub" in subject:
        user_id = int(subject["sub"])
    else:
        # Проверяем, зарегистрирован ли пользователь с таким email
        existing_user = db.query(User).filter(func.lower(User.email) == email_clean).first()
        if existing_user:
            user_id = existing_user.id

    new_app = Application(
        user_id=user_id,
        fee_tier=data.fee_tier,
        full_name=data.full_name,
        phone=data.phone,
        email=data.email.lower().strip(),
        birth_date=data.birth_date,
        birth_country=data.birth_country,
        birth_city=data.birth_city,
        birth_citizenship=data.birth_citizenship,
        previous_citizenship=data.previous_citizenship,
        marital_status=data.marital_status,
        marital_status_date=data.marital_status_date,
        departure_address=data.departure_address,
        addresses_10yr=json.dumps([a.model_dump() for a in data.addresses_10yr], ensure_ascii=False),
        education_name=data.education_name,
        education_year=data.education_year,
        education_specialty=data.education_specialty,
        work_experience=json.dumps([w.model_dump() for w in data.work_experience], ensure_ascii=False),
        lost_citizenship=data.lost_citizenship,
        lost_citizenship_details=data.lost_citizenship_details,
        lithuania_acquaintances=data.lithuania_acquaintances,
        had_visas_5yr=data.had_visas_5yr,
        visas_5yr_details=json.dumps([v.model_dump() for v in (data.visas_5yr_details or [])], ensure_ascii=False),
        had_visa_refusals=data.had_visa_refusals,
        visa_refusals_details=data.visa_refusals_details,
        applied_for_asylum=data.applied_for_asylum,
        asylum_country=data.asylum_country,
        declaration_purpose=data.declaration_purpose,
        declaration_date=data.declaration_date,
        signature_data=data.signature_data,
        visited_countries=json.dumps(data.visited_countries, ensure_ascii=False),
        passport_photo=data.passport_photo,
        license_front_photo=data.license_front_photo,
        license_back_photo=data.license_back_photo,
        police_clearance_photo=data.police_clearance_photo,
        has_visa_or_residence=data.has_visa_or_residence,
        visa_or_residence_photo=data.visa_or_residence_photo,
        visa_or_residence_back_photo=data.visa_or_residence_back_photo,
        status="NEW"
    )

    db.add(new_app)
    db.flush()

    # Сохраняем медиафайлы (фото документов, подпись) в папку uploads/applications/app_{id}/
    # а в базу сохраняем только относительные ссылки на файлы (готово к переносу в S3)
    media_urls = save_application_media(new_app.id, {
        "signature_data": data.signature_data,
        "passport_photo": data.passport_photo,
        "license_front_photo": data.license_front_photo,
        "license_back_photo": data.license_back_photo,
        "police_clearance_photo": data.police_clearance_photo,
        "visa_or_residence_photo": data.visa_or_residence_photo,
        "visa_or_residence_back_photo": data.visa_or_residence_back_photo,
    })

    if "signature_data" in media_urls:
        new_app.signature_data = media_urls["signature_data"]
    if "passport_photo" in media_urls:
        new_app.passport_photo = media_urls["passport_photo"]
    if "license_front_photo" in media_urls:
        new_app.license_front_photo = media_urls["license_front_photo"]
    if "license_back_photo" in media_urls:
        new_app.license_back_photo = media_urls["license_back_photo"]
    if "police_clearance_photo" in media_urls:
        new_app.police_clearance_photo = media_urls["police_clearance_photo"]
    if "visa_or_residence_photo" in media_urls:
        new_app.visa_or_residence_photo = media_urls["visa_or_residence_photo"]
    if "visa_or_residence_back_photo" in media_urls:
        new_app.visa_or_residence_back_photo = media_urls["visa_or_residence_back_photo"]

    db.commit()
    db.refresh(new_app)

    # Мгновенная рассылка события создания анкеты через WebSocket
    await ws_manager.broadcast({
        "type": "APPLICATION_CREATED",
        "data": {
            "id": new_app.id,
            "full_name": new_app.full_name,
            "email": new_app.email,
            "phone": new_app.phone,
            "status": new_app.status,
            "fee_tier": new_app.fee_tier,
            "created_at": new_app.created_at.isoformat() if new_app.created_at else None,
            "user_id": new_app.user_id,
        }
    })

    return {
        "success": True,
        "application_id": new_app.id,
        "status": new_app.status,
        "message": f"Анкета #{new_app.id} успешно подана и сохранена в базе данных"
    }

def purge_expired_cancelled_applications(db: Session, days: int = 7) -> int:
    """
    Автоматическое безвозвратное удаление анкет со статусом CANCELLED,
    отмененных более `days` дней назад. Также очищает файлы PDF и вложения.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    expired_apps = db.query(Application).filter(
        Application.status == "CANCELLED",
        Application.cancelled_at.isnot(None),
        Application.cancelled_at <= cutoff
    ).all()

    purged_count = 0
    for app in expired_apps:
        # Удаляем PDF-файлы
        if os.path.exists(settings.PDFS_DIR):
            for f in os.listdir(settings.PDFS_DIR):
                if f.startswith(f"Declaration_48_countries_app_{app.id}_") or f.startswith(f"Dossier_MIGRIS_app_{app.id}_"):
                    try:
                        os.remove(os.path.join(settings.PDFS_DIR, f))
                    except OSError:
                        pass
        # Удаляем диплом
        if app.diploma_file_path and os.path.exists(app.diploma_file_path):
            try:
                os.remove(app.diploma_file_path)
            except OSError:
                pass

        # Удаляем медиафайлы анкеты (папка uploads/applications/app_{id})
        delete_application_files(app.id)

        db.delete(app)
        purged_count += 1

    if purged_count > 0:
        db.commit()

    return purged_count

@router.get("", response_model=List[ApplicationResponse])
def list_applications(db: Session = Depends(get_db)):
    """
    Получение списка всех поданных анкет для HR и менеджеров.
    Автоматически очищает отмененные анкеты старше 7 дней.
    """
    purge_expired_cancelled_applications(db, days=7)
    apps = db.query(Application).order_by(Application.created_at.desc()).all()
    return apps

@router.get("/my", response_model=List[ApplicationResponse])
def get_my_applications(
    subject: dict[str, Any] = Depends(get_current_subject),
    db: Session = Depends(get_db)
):
    """
    Получение всех анкет текущего авторизованного пользователя.
    Автоматически очищает отмененные анкеты старше 7 дней.
    """
    purge_expired_cancelled_applications(db, days=7)
    user_id = int(subject["sub"])
    user_email = str(subject.get("email", "")).lower().strip()

    # Привязываем ранее поданные анкеты с этого email к текущему пользователю
    if user_email:
        db.query(Application).filter(
            func.lower(Application.email) == user_email,
            Application.user_id.is_(None)
        ).update({"user_id": user_id}, synchronize_session=False)
        db.commit()

    apps = db.query(Application).filter(
        (Application.user_id == user_id) | (func.lower(Application.email) == user_email)
    ).order_by(Application.created_at.desc()).all()
    
    return apps

@router.get("/{app_id}")
def get_application_details(app_id: int, db: Session = Depends(get_db)):
    """
    Получение детальной информации по анкете по ID.
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    return app

@router.patch("/{app_id}/status")
async def update_status(
    app_id: int,
    new_status: str = Body(..., embed=True),
    db: Session = Depends(get_db)
):
    """
    Изменение статуса анкеты менеджером/HR (NEW, IN_REVIEW, APPROVED, REJECTED).
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    
    app.status = new_status
    if new_status == "CANCELLED":
        app.cancelled_at = datetime.now(timezone.utc)
    else:
        app.cancelled_at = None
    db.commit()
    db.refresh(app)

    # Мгновенная рассылка обновления статуса через WebSocket
    await ws_manager.broadcast({
        "type": "STATUS_UPDATED",
        "data": {
            "id": app.id,
            "status": app.status,
            "user_id": app.user_id,
            "email": app.email,
            "full_name": app.full_name,
            "cancelled_at": app.cancelled_at.isoformat() if app.cancelled_at else None,
        }
    })

    return {"success": True, "id": app.id, "new_status": app.status}

@router.put("/{app_id}")
async def update_application(
    app_id: int,
    data: ApplicationUpdate,
    db: Session = Depends(get_db),
    subject: Optional[dict[str, Any]] = Depends(get_optional_current_subject)
):
    """
    Обновление данных анкеты (PUT).
    Доступно владельцу анкеты (водителю) или менеджерам (HR/admin).
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")

    # Проверка прав доступа: если передан токен
    if subject and "sub" in subject:
        user_id = int(subject["sub"])
        user_role = subject.get("role", "user")
        if user_role not in ["admin", "hr"] and app.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="У вас нет прав на редактирование этой анкеты"
            )

    # Обновление полей анкеты
    if data.full_name is not None:
        app.full_name = data.full_name.strip()
    if data.phone is not None:
        app.phone = data.phone.strip()
    if data.email is not None:
        app.email = str(data.email).lower().strip()
    if data.fee_tier is not None:
        app.fee_tier = data.fee_tier
    if data.status is not None:
        app.status = data.status

    if data.birth_date is not None:
        app.birth_date = data.birth_date
    if data.birth_country is not None:
        app.birth_country = data.birth_country
    if data.birth_city is not None:
        app.birth_city = data.birth_city
    if data.birth_citizenship is not None:
        app.birth_citizenship = data.birth_citizenship
    if data.previous_citizenship is not None:
        app.previous_citizenship = data.previous_citizenship

    if data.marital_status is not None:
        app.marital_status = data.marital_status
    if data.marital_status_date is not None:
        app.marital_status_date = data.marital_status_date

    if data.departure_address is not None:
        app.departure_address = data.departure_address
    if data.addresses_10yr is not None:
        app.addresses_10yr = json.dumps([a.model_dump() for a in data.addresses_10yr], ensure_ascii=False)

    if data.education_name is not None:
        app.education_name = data.education_name
    if data.education_year is not None:
        app.education_year = data.education_year
    if data.education_specialty is not None:
        app.education_specialty = data.education_specialty
    if data.diploma_uploaded is not None and not data.diploma_uploaded:
        app.diploma_file_path = None

    if data.work_experience is not None:
        app.work_experience = json.dumps([w.model_dump() for w in data.work_experience], ensure_ascii=False)

    if data.lost_citizenship is not None:
        app.lost_citizenship = data.lost_citizenship
    if data.lost_citizenship_details is not None:
        app.lost_citizenship_details = data.lost_citizenship_details
    if data.lithuania_acquaintances is not None:
        app.lithuania_acquaintances = data.lithuania_acquaintances
    if data.had_visas_5yr is not None:
        app.had_visas_5yr = data.had_visas_5yr
    if data.visas_5yr_details is not None:
        app.visas_5yr_details = json.dumps([v.model_dump() for v in data.visas_5yr_details], ensure_ascii=False)
    if data.had_visa_refusals is not None:
        app.had_visa_refusals = data.had_visa_refusals
    if data.visa_refusals_details is not None:
        app.visa_refusals_details = data.visa_refusals_details
    if data.applied_for_asylum is not None:
        app.applied_for_asylum = data.applied_for_asylum
    if data.asylum_country is not None:
        app.asylum_country = data.asylum_country

    if data.declaration_purpose is not None:
        app.declaration_purpose = data.declaration_purpose
    if data.declaration_date is not None:
        app.declaration_date = data.declaration_date
    if data.signature_data is not None:
        app.signature_data = data.signature_data
    if data.visited_countries is not None:
        app.visited_countries = json.dumps(data.visited_countries, ensure_ascii=False)

    # Обновление прикрепленных документов и фотографий с сохранением на диск
    update_media = {}
    if data.signature_data is not None:
        update_media["signature_data"] = data.signature_data
    if data.passport_photo is not None:
        update_media["passport_photo"] = data.passport_photo
    if data.license_front_photo is not None:
        update_media["license_front_photo"] = data.license_front_photo
    if data.license_back_photo is not None:
        update_media["license_back_photo"] = data.license_back_photo
    if data.police_clearance_photo is not None:
        update_media["police_clearance_photo"] = data.police_clearance_photo
    if data.visa_or_residence_photo is not None:
        update_media["visa_or_residence_photo"] = data.visa_or_residence_photo
    if data.visa_or_residence_back_photo is not None:
        update_media["visa_or_residence_back_photo"] = data.visa_or_residence_back_photo

    if update_media:
        saved_urls = save_application_media(app.id, update_media)
        for field_name, url in saved_urls.items():
            setattr(app, field_name, url)

    if data.has_visa_or_residence is not None:
        app.has_visa_or_residence = data.has_visa_or_residence

    # Удаляем кэшированные файлы PDF для регенерации с новыми данными
    if os.path.exists(settings.PDFS_DIR):
        for f in os.listdir(settings.PDFS_DIR):
            if f.startswith(f"Declaration_48_countries_app_{app.id}_") or f.startswith(f"Dossier_MIGRIS_app_{app.id}_"):
                try:
                    os.remove(os.path.join(settings.PDFS_DIR, f))
                except OSError:
                    pass

    db.commit()
    db.refresh(app)

    # Мгновенная рассылка обновления анкеты через WebSocket
    await ws_manager.broadcast({
        "type": "APPLICATION_UPDATED",
        "data": {
            "id": app.id,
            "full_name": app.full_name,
            "email": app.email,
            "phone": app.phone,
            "status": app.status,
            "fee_tier": app.fee_tier,
            "user_id": app.user_id,
        }
    })

    return {
        "success": True,
        "message": f"Анкета #{app.id} успешно обновлена",
        "application": app
    }

@router.delete("/{app_id}")
@router.post("/{app_id}/cancel")
async def cancel_or_delete_application(
    app_id: int,
    permanent: bool = False,
    db: Session = Depends(get_db),
    subject: Optional[dict[str, Any]] = Depends(get_optional_current_subject)
):
    """
    Отмена анкеты: переводит в статус 'CANCELLED' ('Анкета отменена') с фиксацией времени.
    Через 7 дней анкета будет автоматически и безвозвратно удалена из системы.
    Если permanent=True (только HR/admin), выполняет немедленное жесткое удаление.
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")

    # Проверка прав доступа:
    if subject and "sub" in subject:
        user_id = int(subject["sub"])
        user_role = subject.get("role", "user")
        if user_role not in ["admin", "hr"] and app.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="У вас нет прав на отмену этой анкеты"
            )

    if permanent:
        user_id = app.user_id
        deleted_id = app.id

        if os.path.exists(settings.PDFS_DIR):
            for f in os.listdir(settings.PDFS_DIR):
                if f.startswith(f"Declaration_48_countries_app_{deleted_id}_") or f.startswith(f"Dossier_MIGRIS_app_{deleted_id}_"):
                    try:
                        os.remove(os.path.join(settings.PDFS_DIR, f))
                    except OSError:
                        pass

        if app.diploma_file_path and os.path.exists(app.diploma_file_path):
            try:
                os.remove(app.diploma_file_path)
            except OSError:
                pass

        # Удаляем медиафайлы анкеты
        delete_application_files(deleted_id)

        db.delete(app)
        db.commit()

        await ws_manager.broadcast({
            "type": "APPLICATION_DELETED",
            "data": {
                "id": deleted_id,
                "user_id": user_id,
            }
        })

        return {
            "success": True,
            "message": f"Анкета #{deleted_id} безвозвратно удалена из базы",
            "deleted_id": deleted_id
        }

    # Мягкая отмена: устанавливаем статус CANCELLED
    app.status = "CANCELLED"
    app.cancelled_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(app)

    await ws_manager.broadcast({
        "type": "STATUS_UPDATED",
        "data": {
            "id": app.id,
            "status": app.status,
            "user_id": app.user_id,
            "email": app.email,
            "full_name": app.full_name,
            "cancelled_at": app.cancelled_at.isoformat() if app.cancelled_at else None,
        }
    })

    return {
        "success": True,
        "message": f"Анкета #{app.id} отменена и будет автоматически удалена через 7 дней",
        "id": app.id,
        "status": app.status,
        "cancelled_at": app.cancelled_at.isoformat() if app.cancelled_at else None
    }

@router.post("/{app_id}/restore")
async def restore_application(
    app_id: int,
    db: Session = Depends(get_db),
    subject: Optional[dict[str, Any]] = Depends(get_optional_current_subject)
):
    """
    Восстановление отмененной анкеты обратно в активный статус.
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")

    if subject and "sub" in subject:
        user_id = int(subject["sub"])
        user_role = subject.get("role", "user")
        if user_role not in ["admin", "hr"] and app.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="У вас нет прав на восстановление этой анкеты"
            )

    app.status = "IN_REVIEW" if (subject and subject.get("role") in ["admin", "hr"]) else "NEW"
    app.cancelled_at = None
    db.commit()
    db.refresh(app)

    await ws_manager.broadcast({
        "type": "STATUS_UPDATED",
        "data": {
            "id": app.id,
            "status": app.status,
            "user_id": app.user_id,
            "email": app.email,
            "full_name": app.full_name,
            "cancelled_at": None,
        }
    })

    return {
        "success": True,
        "message": f"Анкета #{app.id} успешно восстановлена",
        "id": app.id,
        "status": app.status
    }

@router.get("/{app_id}/declaration-pdf")
def download_declaration_pdf(
    app_id: int, 
    download: bool = False,
    db: Session = Depends(get_db)
):
    """
    Скачивание или просмотр официального бланка 48 стран Департамента миграции Литвы с подписью.
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")

    pdf_dir = settings.PDFS_DIR
    os.makedirs(pdf_dir, exist_ok=True)
    clean_name = re.sub(r'[^a-zA-Z0-9а-яА-ЯёЁ]', '_', app.full_name)
    pdf_path = os.path.join(pdf_dir, f"Declaration_48_countries_app_{app.id}_{clean_name}.pdf")

    generate_lithuania_declaration_pdf(app, pdf_path)

    disposition = "attachment" if download else "inline"
    return FileResponse(
        path=pdf_path,
        filename=f"Declaration_48_countries_app_{app.id}_{clean_name}.pdf",
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="Declaration_48_countries_app_{app.id}.pdf"'}
    )

@router.get("/{app_id}/dossier-pdf")
def download_dossier_pdf(
    app_id: int, 
    download: bool = False,
    db: Session = Depends(get_db)
):
    """
    Скачивание или просмотр сводного досье на ВНЖ (MIGRIS) со всеми 14 вопросами.
    """
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Анкета не найдена")

    pdf_dir = settings.PDFS_DIR
    os.makedirs(pdf_dir, exist_ok=True)
    clean_name = re.sub(r'[^a-zA-Z0-9а-яА-ЯёЁ]', '_', app.full_name)
    pdf_path = os.path.join(pdf_dir, f"Dossier_MIGRIS_app_{app.id}_{clean_name}.pdf")

    generate_dossier_pdf(app, pdf_path)

    disposition = "attachment" if download else "inline"
    return FileResponse(
        path=pdf_path,
        filename=f"Dossier_MIGRIS_app_{app.id}_{clean_name}.pdf",
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="Dossier_MIGRIS_app_{app.id}.pdf"'}
    )
