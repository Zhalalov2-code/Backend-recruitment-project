"""
Простые операции над анкетами: файлы, purge, обновление полей.
"""
import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..core.config import settings
from ..models.application import Application
from ..models.message import ApplicationChatRead, ApplicationMessage
from ..schemas.application import ApplicationUpdate
from .storage_service import delete_application_files, save_application_media


ALLOWED_STATUSES = {
    "NEW",
    "IN_REVIEW",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
    "PERMIT_ISSUED",
}

DEFAULT_PERMIT_MESSAGE = (
    "Your residence permit (VNH) has been issued and is ready. "
    "Please download the attached PDF."
)


def delete_app_pdfs(app_id: int) -> None:
    if not os.path.exists(settings.PDFS_DIR):
        return
    for name in os.listdir(settings.PDFS_DIR):
        if name.startswith(f"Declaration_48_countries_app_{app_id}_") or name.startswith(
            f"Dossier_MIGRIS_app_{app_id}_"
        ):
            try:
                os.remove(os.path.join(settings.PDFS_DIR, name))
            except OSError:
                pass


def hard_delete_application(db: Session, app: Application) -> int:
    """Полное удаление анкеты и файлов. Возвращает id."""
    app_id = app.id
    db.query(ApplicationMessage).filter(
        ApplicationMessage.application_id == app_id
    ).delete(synchronize_session=False)
    db.query(ApplicationChatRead).filter(
        ApplicationChatRead.application_id == app_id
    ).delete(synchronize_session=False)
    delete_app_pdfs(app_id)
    if app.diploma_file_path and os.path.exists(app.diploma_file_path):
        try:
            os.remove(app.diploma_file_path)
        except OSError:
            pass
    delete_application_files(app_id)
    db.delete(app)
    db.commit()
    return app_id


def purge_expired_cancelled(db: Session, days: int = 7) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    expired = (
        db.query(Application)
        .filter(
            Application.status == "CANCELLED",
            Application.cancelled_at.isnot(None),
            Application.cancelled_at <= cutoff,
        )
        .all()
    )
    count = 0
    for app in expired:
        hard_delete_application(db, app)
        count += 1
    return count


def apply_application_update(app: Application, data: ApplicationUpdate) -> None:
    """Копирует переданные поля в модель. Без магии."""
    simple_fields = [
        "full_name", "phone", "fee_tier", "status",
        "birth_date", "birth_country", "birth_city", "birth_citizenship",
        "previous_citizenship", "marital_status", "marital_status_date",
        "departure_address", "education_name", "education_year", "education_specialty",
        "lost_citizenship", "lost_citizenship_details", "lithuania_acquaintances",
        "had_visas_5yr", "had_visa_refusals", "visa_refusals_details",
        "applied_for_asylum", "asylum_country",
        "declaration_purpose", "declaration_date",
        "has_visa_or_residence",
    ]

    for field in simple_fields:
        value = getattr(data, field, None)
        if value is None:
            continue
        if field in ("full_name", "phone") and isinstance(value, str):
            value = value.strip()
        if field == "status" and value not in ALLOWED_STATUSES:
            continue
        setattr(app, field, value)

    if data.email is not None:
        app.email = str(data.email).lower().strip()

    if data.addresses_10yr is not None:
        app.addresses_10yr = json.dumps(
            [a.model_dump() for a in data.addresses_10yr], ensure_ascii=False
        )
    if data.work_experience is not None:
        app.work_experience = json.dumps(
            [w.model_dump() for w in data.work_experience], ensure_ascii=False
        )
    if data.visas_5yr_details is not None:
        app.visas_5yr_details = json.dumps(
            [v.model_dump() for v in data.visas_5yr_details], ensure_ascii=False
        )
    if data.visited_countries is not None:
        app.visited_countries = json.dumps(data.visited_countries, ensure_ascii=False)

    if data.diploma_uploaded is not None and not data.diploma_uploaded:
        app.diploma_file_path = None

    media = {}
    for field in (
        "signature_data",
        "passport_photo",
        "license_front_photo",
        "license_back_photo",
        "police_clearance_photo",
        "visa_or_residence_photo",
        "visa_or_residence_back_photo",
    ):
        value = getattr(data, field, None)
        if value is not None:
            media[field] = value

    if media:
        saved = save_application_media(app.id, media)
        for field_name, url in saved.items():
            setattr(app, field_name, url)

    delete_app_pdfs(app.id)


def ws_app_created(app: Application) -> dict:
    return {
        "type": "APPLICATION_CREATED",
        "data": {
            "id": app.id,
            "tracking_number": app.tracking_number,
            "status": app.status,
            "fee_tier": app.fee_tier,
            "created_at": app.created_at.isoformat() if app.created_at else None,
            "user_id": app.user_id,
        },
    }


def ws_status_updated(app: Application) -> dict:
    return {
        "type": "STATUS_UPDATED",
        "data": {
            "id": app.id,
            "tracking_number": app.tracking_number,
            "status": app.status,
            "user_id": app.user_id,
            "cancelled_at": app.cancelled_at.isoformat() if app.cancelled_at else None,
        },
    }


def ws_app_updated(app: Application) -> dict:
    return {
        "type": "APPLICATION_UPDATED",
        "data": {
            "id": app.id,
            "tracking_number": app.tracking_number,
            "status": app.status,
            "fee_tier": app.fee_tier,
            "user_id": app.user_id,
        },
    }


def ws_app_deleted(app_id: int, user_id: int | None) -> dict:
    return {
        "type": "APPLICATION_DELETED",
        "data": {"id": app_id, "user_id": user_id},
    }


