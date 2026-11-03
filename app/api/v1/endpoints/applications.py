"""
Анкеты водителей.
Чтение и изменение — только владелец или HR/admin.
Подача (POST) допускается и без токена.
"""
import json
import re
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ....core.database import get_db
from ....core.deps import (
    CurrentUser,
    OptionalUser,
    StaffUser,
    require_app_access,
    is_staff,
)
from ....core.websocket import ws_manager
from ....core.config import settings
from ....models.application import Application
from ....models.user import User
from ....schemas.application import (
    ApplicationCreate,
    ApplicationListItem,
    ApplicationListPage,
    ApplicationResponse,
    ApplicationUpdate,
    IssuePermitRequest,
)
from ....schemas.message import MessageCreate, MessagePage, MessageResponse
from ....services.pdf_service import generate_lithuania_declaration_pdf, generate_dossier_pdf
from ....services.storage_service import save_application_media, save_residence_permit_pdf
from ....services import chat_service
from ....services.application_service import (
    ALLOWED_STATUSES,
    DEFAULT_PERMIT_MESSAGE,
    apply_application_update,
    hard_delete_application,
    purge_expired_cancelled,
    ws_app_created,
    ws_app_deleted,
    ws_app_updated,
    ws_status_updated,
)

router = APIRouter()


def _get_app_or_404(db: Session, app_id: int) -> Application:
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return app


@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_application(
    data: ApplicationCreate,
    user: OptionalUser,
    db: Session = Depends(get_db),
):
    if not data.full_name or len(data.full_name.strip()) < 2:
        raise HTTPException(status_code=400, detail="Please provide the applicant full name")
    if not data.phone or len(data.phone.strip()) < 5:
        raise HTTPException(status_code=400, detail="Please provide a contact phone number")
    if not data.signature_data or len(data.signature_data.strip()) < 50:
        raise HTTPException(status_code=400, detail="Application cannot be submitted without a digital signature")

    email_clean = data.email.lower().strip()
    user_id = user.id if user else None
    if user_id is None:
        existing = db.query(User).filter(func.lower(User.email) == email_clean).first()
        if existing:
            user_id = existing.id

    new_app = Application(
        user_id=user_id,
        fee_tier=data.fee_tier,
        full_name=data.full_name,
        phone=data.phone,
        email=email_clean,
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
        visas_5yr_details=json.dumps(
            [v.model_dump() for v in (data.visas_5yr_details or [])], ensure_ascii=False
        ),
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
        status="NEW",
    )

    db.add(new_app)
    db.flush()

    media_urls = save_application_media(
        new_app.id,
        {
            "signature_data": data.signature_data,
            "passport_photo": data.passport_photo,
            "license_front_photo": data.license_front_photo,
            "license_back_photo": data.license_back_photo,
            "police_clearance_photo": data.police_clearance_photo,
            "visa_or_residence_photo": data.visa_or_residence_photo,
            "visa_or_residence_back_photo": data.visa_or_residence_back_photo,
        },
    )
    for field_name, url in media_urls.items():
        setattr(new_app, field_name, url)

    db.commit()
    db.refresh(new_app)
    await ws_manager.broadcast(ws_app_created(new_app))

    return {
        "success": True,
        "application_id": new_app.id,
        "status": new_app.status,
        "message": f"Анкета #{new_app.id} успешно подана и сохранена в базе данных",
    }


_LIST_COLUMNS = (
    Application.id,
    Application.created_at,
    Application.status,
    Application.full_name,
    Application.phone,
    Application.email,
    Application.fee_tier,
    Application.birth_date,
    Application.birth_citizenship,
    Application.departure_address,
    Application.user_id,
    Application.cancelled_at,
    Application.has_visa_or_residence,
    Application.residence_permit_pdf,
    Application.residence_permit_message,
    Application.residence_permit_issued_at,
)


def _list_page(query, *, limit: int, offset: int) -> ApplicationListPage:
    total = query.count()
    rows = (
        query.with_entities(*_LIST_COLUMNS)
        .order_by(Application.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = [
        ApplicationListItem(
            id=row.id,
            created_at=row.created_at,
            status=row.status,
            full_name=row.full_name,
            phone=row.phone,
            email=row.email,
            fee_tier=row.fee_tier,
            birth_date=row.birth_date,
            birth_citizenship=row.birth_citizenship,
            departure_address=row.departure_address,
            user_id=row.user_id,
            cancelled_at=row.cancelled_at,
            has_visa_or_residence=row.has_visa_or_residence,
            residence_permit_pdf=row.residence_permit_pdf,
            residence_permit_message=row.residence_permit_message,
            residence_permit_issued_at=row.residence_permit_issued_at,
        )
        for row in rows
    ]
    return ApplicationListPage(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.get("", response_model=ApplicationListPage)
def list_applications(
    staff: StaffUser,
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    return _list_page(db.query(Application), limit=limit, offset=offset)


@router.get("/my", response_model=ApplicationListPage)
def get_my_applications(
    user: CurrentUser,
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    email = (user.email or "").lower().strip()

    if email:
        db.query(Application).filter(
            func.lower(Application.email) == email,
            Application.user_id.is_(None),
        ).update({"user_id": user.id}, synchronize_session=False)
        db.commit()

    q = db.query(Application).filter(
        (Application.user_id == user.id) | (func.lower(Application.email) == email)
    )
    return _list_page(q, limit=limit, offset=offset)


@router.post("/purge-cancelled", status_code=status.HTTP_200_OK)
def purge_cancelled_applications(
    staff: StaffUser,
    db: Session = Depends(get_db),
    days: int = Query(7, ge=1, le=365),
):
    """Hard-delete cancelled applications older than N days (off the list GET path)."""
    deleted = purge_expired_cancelled(db, days=days)
    return {"success": True, "deleted": deleted, "days": days}


@router.get("/{app_id}")
def get_application_details(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    return app


@router.get("/{app_id}/messages", response_model=MessagePage)
def list_application_messages(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
    before_id: int | None = None,
    limit: int = 50,
):
    """Legacy alias — prefer GET /api/v1/chat/threads/{id}/messages."""
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    return chat_service.list_messages_page(db, app_id, before_id=before_id, limit=limit)


@router.post("/{app_id}/messages", response_model=MessageResponse)
async def create_application_message(
    app_id: int,
    data: MessageCreate,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Legacy alias — prefer POST /api/v1/chat/threads/{id}/messages."""
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    msg, app = chat_service.create_message(
        db,
        app=app,
        user=user,
        body=data.body,
        file_base64=data.file_base64,
        file_name=data.file_name,
        issue_permit=data.issue_permit,
    )
    payload = chat_service.ws_chat_message(msg, user.full_name, user.role, app.user_id)
    await ws_manager.notify_application_parties(payload, app_user_id=app.user_id)
    if msg.is_permit:
        await ws_manager.notify_application_parties(
            ws_status_updated(app), app_user_id=app.user_id
        )
    return chat_service.message_to_response(msg, user)


@router.patch("/{app_id}/status")
async def update_status(
    app_id: int,
    staff: StaffUser,
    new_status: str = Body(..., embed=True),
    db: Session = Depends(get_db),
):
    if new_status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")

    app = _get_app_or_404(db, app_id)
    app.status = new_status
    app.cancelled_at = datetime.now(timezone.utc) if new_status == "CANCELLED" else None
    db.commit()
    db.refresh(app)
    await ws_manager.broadcast(ws_status_updated(app))
    return {"success": True, "id": app.id, "new_status": app.status}


@router.post("/{app_id}/issue-permit")
async def issue_residence_permit(
    app_id: int,
    data: IssuePermitRequest,
    staff: StaffUser,
    db: Session = Depends(get_db),
):
    """HR/admin attaches issued residence-permit PDF + message for the driver."""
    app = _get_app_or_404(db, app_id)

    if app.status == "CANCELLED":
        raise HTTPException(
            status_code=400,
            detail="Cannot issue a residence permit for a cancelled application",
        )

    if not data.pdf_base64 or not data.pdf_base64.strip():
        raise HTTPException(status_code=400, detail="PDF file is required")

    saved = save_residence_permit_pdf(app.id, data.pdf_base64.strip())
    if not saved:
        raise HTTPException(
            status_code=400,
            detail="Invalid PDF file. Upload a valid application/pdf document",
        )

    message = (data.message or "").strip() or DEFAULT_PERMIT_MESSAGE
    app.residence_permit_pdf = saved
    app.residence_permit_message = message
    app.residence_permit_issued_at = datetime.now(timezone.utc)
    app.status = "PERMIT_ISSUED"
    app.cancelled_at = None

    db.commit()
    db.refresh(app)
    await ws_manager.broadcast(ws_status_updated(app))

    return {
        "success": True,
        "id": app.id,
        "status": app.status,
        "residence_permit_pdf": app.residence_permit_pdf,
        "residence_permit_message": app.residence_permit_message,
        "residence_permit_issued_at": (
            app.residence_permit_issued_at.isoformat()
            if app.residence_permit_issued_at
            else None
        ),
        "message": "Residence permit issued successfully",
    }


@router.put("/{app_id}")
async def update_application(
    app_id: int,
    data: ApplicationUpdate,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)

    # Смену статуса обычный пользователь не делает
    if not is_staff(user) and data.status is not None:
        data = data.model_copy(update={"status": None})

    apply_application_update(app, data)
    # Invalidate cached PDFs so next download regenerates
    app.declaration_pdf_path = None
    app.dossier_pdf_path = None
    db.commit()
    db.refresh(app)
    await ws_manager.broadcast(ws_app_updated(app))
    return {
        "success": True,
        "message": f"Анкета #{app.id} успешно обновлена",
        "application": app,
    }


@router.delete("/{app_id}")
@router.post("/{app_id}/cancel")
async def cancel_or_delete_application(
    app_id: int,
    user: CurrentUser,
    permanent: bool = False,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)

    if permanent:
        if not is_staff(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permanent delete is available only to HR/admin",
            )
        owner_id = app.user_id
        deleted_id = hard_delete_application(db, app)
        await ws_manager.broadcast(ws_app_deleted(deleted_id, owner_id))
        return {
            "success": True,
            "message": f"Анкета #{deleted_id} безвозвратно удалена из базы",
            "deleted_id": deleted_id,
        }

    app.status = "CANCELLED"
    app.cancelled_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(app)
    await ws_manager.broadcast(ws_status_updated(app))
    return {
        "success": True,
        "message": f"Анкета #{app.id} отменена и будет автоматически удалена через 7 дней",
        "id": app.id,
        "status": app.status,
        "cancelled_at": app.cancelled_at.isoformat() if app.cancelled_at else None,
    }


@router.post("/{app_id}/restore")
async def restore_application(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)

    app.status = "IN_REVIEW" if is_staff(user) else "NEW"
    app.cancelled_at = None
    db.commit()
    db.refresh(app)
    await ws_manager.broadcast(ws_status_updated(app))
    return {
        "success": True,
        "message": f"Анкета #{app.id} успешно восстановлена",
        "id": app.id,
        "status": app.status,
    }


def _pdf_response(
    db: Session,
    app: Application,
    kind: str,
    download: bool,
) -> FileResponse:
    import os
    from concurrent.futures import ThreadPoolExecutor

    clean_name = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ]", "_", app.full_name or "applicant")
    if kind == "declaration":
        filename = f"Declaration_48_countries_app_{app.id}_{clean_name}.pdf"
        path = f"{settings.PDFS_DIR}/{filename}"
        cached = app.declaration_pdf_path
        generator = generate_lithuania_declaration_pdf
        cache_attr = "declaration_pdf_path"
    else:
        filename = f"Dossier_MIGRIS_app_{app.id}_{clean_name}.pdf"
        path = f"{settings.PDFS_DIR}/{filename}"
        cached = app.dossier_pdf_path
        generator = generate_dossier_pdf
        cache_attr = "dossier_pdf_path"

    if cached and os.path.isfile(cached):
        path = cached
    elif os.path.isfile(path) and cached == path:
        pass
    else:
        # CPU-heavy ReportLab off the event-loop thread when called from async paths;
        # sync routes still benefit from reuse via cache on subsequent hits.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(generator, app, path).result()
        setattr(app, cache_attr, path)
        db.commit()

    disposition = "attachment" if download else "inline"
    return FileResponse(
        path=path,
        filename=filename,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


@router.get("/{app_id}/declaration-pdf")
def download_declaration_pdf(
    app_id: int,
    user: CurrentUser,
    download: bool = False,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    return _pdf_response(db, app, "declaration", download)


@router.get("/{app_id}/dossier-pdf")
def download_dossier_pdf(
    app_id: int,
    user: CurrentUser,
    download: bool = False,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    return _pdf_response(db, app, "dossier", download)
