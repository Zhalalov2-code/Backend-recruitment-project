"""
Production chat API: threads, messages, unread, mark-read, multipart uploads.
"""
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ....core.database import get_db
from ....core.deps import CurrentUser, require_app_access
from ....core.websocket import ws_manager
from ....models.application import Application
from ....models.user import User
from ....schemas.message import (
    MarkReadRequest,
    MessageCreate,
    MessageUpdate,
    MessagePage,
    MessageResponse,
    ChatContact,
    ChatThreadResponse,
    CreateChatThreadRequest,
    UnreadSummary,
)
from ....services import chat_service
from ....services.application_service import ws_status_updated
from ....services.chat_email_service import run_offline_chat_email_job

router = APIRouter()


def _get_app_or_404(db: Session, app_id: int) -> Application:
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return app


async def _notify_new_message(
    db: Session,
    msg,
    app: Application,
    sender: User,
    background_tasks: BackgroundTasks,
):
    payload = chat_service.ws_chat_message(
        msg, sender.full_name, sender.role, app.user_id
    )
    await ws_manager.notify_application_parties(
        payload,
        app_user_id=app.user_id,
        extra_user_ids={sender.id},
    )
    if msg.is_permit:
        await ws_manager.notify_application_parties(
            ws_status_updated(app),
            app_user_id=app.user_id,
        )

    # Unread badge updates for other connected parties (batch, no per-user N+1)
    recipient_ids: set[int] = set()
    if app.user_id and app.user_id != sender.id:
        recipient_ids.add(app.user_id)
    for _ws, meta in list(ws_manager.active.items()):
        uid = meta.get("user_id")
        role = meta.get("role")
        if not uid or uid == sender.id:
            continue
        if role in ("hr", "admin"):
            recipient_ids.add(uid)

    totals = chat_service.total_unread_for_users(db, list(recipient_ids))
    for uid, total in totals.items():
        if uid not in recipient_ids:
            continue
        await ws_manager.send_to_user_ids(
            chat_service.ws_unread_ping(uid, app.id, total),
            {uid},
        )

    # Offline counterpart → email in background (SMTP must not block the event loop)
    background_tasks.add_task(
        run_offline_chat_email_job,
        msg.id,
        app.id,
        sender.id,
    )


@router.get("/threads", response_model=List[ChatThreadResponse])
def list_chat_threads(
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    return chat_service.build_threads(db, user)


@router.get("/contacts", response_model=List[ChatContact])
def list_chat_contacts(
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Users available for starting a new chat."""
    return chat_service.list_contacts(db, user)


@router.post("/threads", response_model=ChatThreadResponse)
def create_or_open_chat_thread(
    data: CreateChatThreadRequest,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Open (or create empty) chat with selected user."""
    return chat_service.open_thread_for_user(
        db,
        current=user,
        target_user_id=data.user_id,
        application_id=data.application_id,
    )


@router.get("/unread", response_model=UnreadSummary)
def get_unread_summary(
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    return chat_service.unread_summary(db, user)


@router.get("/threads/{app_id}/messages", response_model=MessagePage)
def list_thread_messages(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
    before_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=100),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    return chat_service.list_messages_page(
        db,
        app_id,
        viewer=user,
        app=app,
        before_id=before_id,
        limit=limit,
    )


@router.post("/threads/{app_id}/messages", response_model=MessageResponse)
async def post_thread_message_json(
    app_id: int,
    data: MessageCreate,
    user: CurrentUser,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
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
    await _notify_new_message(db, msg, app, user, background_tasks)
    return chat_service.message_to_response(msg, user)


@router.post("/threads/{app_id}/messages/upload", response_model=MessageResponse)
async def post_thread_message_upload(
    app_id: int,
    user: CurrentUser,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    body: Optional[str] = Form(None),
    issue_permit: bool = Form(False),
    file: Optional[UploadFile] = File(None),
):
    """Multipart upload — preferred for large PDFs/images."""
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)

    file_bytes = None
    file_mime = None
    file_name = None
    if file is not None:
        file_bytes = await file.read()
        file_mime = file.content_type or "application/octet-stream"
        file_name = file.filename

    msg, app = chat_service.create_message(
        db,
        app=app,
        user=user,
        body=body,
        file_bytes=file_bytes,
        file_mime=file_mime,
        file_name=file_name,
        issue_permit=issue_permit,
    )
    await _notify_new_message(db, msg, app, user, background_tasks)
    return chat_service.message_to_response(msg, user)


@router.post("/threads/{app_id}/read")
async def mark_thread_read(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
    data: MarkReadRequest | None = None,
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    message_id = data.message_id if data else None
    row = chat_service.mark_read(db, app, user, message_id)
    total = chat_service.total_unread(db, user)
    # Live-sync badge across tabs/devices for the reader
    await ws_manager.send_to_user_ids(
        chat_service.ws_unread_ping(
            user.id,
            app_id,
            total,
            thread_unread=0,
        ),
        {user.id},
    )
    # Notify counterpart so their ticks flip to "read"
    await ws_manager.notify_application_parties(
        chat_service.ws_chat_read(
            application_id=app.id,
            reader_id=user.id,
            last_read_message_id=int(row.last_read_message_id or 0),
            app_user_id=app.user_id,
        ),
        app_user_id=app.user_id,
        extra_user_ids={user.id},
    )
    return {
        "success": True,
        "application_id": app_id,
        "last_read_message_id": row.last_read_message_id,
        "total_unread": total,
        "thread_unread": 0,
    }


@router.get("/threads/{app_id}/messages/{message_id}", response_model=MessageResponse)
def get_thread_message(
    app_id: int,
    message_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    msg = chat_service.get_message_or_404(db, app_id, message_id)
    sender = db.query(User).filter(User.id == msg.sender_id).first()
    return chat_service.message_to_response(msg, sender)


@router.patch("/threads/{app_id}/messages/{message_id}", response_model=MessageResponse)
async def update_thread_message(
    app_id: int,
    message_id: int,
    data: MessageUpdate,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    msg = chat_service.get_message_or_404(db, app_id, message_id)
    msg = chat_service.update_message(db, msg=msg, user=user, body=data.body)
    sender = db.query(User).filter(User.id == msg.sender_id).first()
    await ws_manager.notify_application_parties(
        chat_service.ws_chat_message_updated(
            msg,
            sender.full_name if sender else user.full_name,
            sender.role if sender else user.role,
            app.user_id,
        ),
        app_user_id=app.user_id,
        extra_user_ids={user.id},
    )
    return chat_service.message_to_response(msg, sender or user)


@router.delete("/threads/{app_id}/messages/{message_id}", response_model=MessageResponse)
async def delete_thread_message(
    app_id: int,
    message_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    msg = chat_service.get_message_or_404(db, app_id, message_id)
    msg = chat_service.soft_delete_message(db, msg=msg, user=user)
    sender = db.query(User).filter(User.id == msg.sender_id).first()
    await ws_manager.notify_application_parties(
        chat_service.ws_chat_message_deleted(msg, app.user_id),
        app_user_id=app.user_id,
        extra_user_ids={user.id},
    )
    return chat_service.message_to_response(msg, sender or user)


@router.delete("/threads/{app_id}")
async def clear_chat_thread(
    app_id: int,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    """Hard-delete the chat thread: messages, read cursors, and chat files."""
    app = _get_app_or_404(db, app_id)
    require_app_access(user, app)
    deleted_count = chat_service.clear_thread(db, app=app, user=user)
    await ws_manager.notify_application_parties(
        {
            "type": "CHAT_THREAD_CLEARED",
            "data": {
                "application_id": app.id,
                "user_id": app.user_id,
                "deleted_count": deleted_count,
            },
        },
        app_user_id=app.user_id,
        extra_user_ids={user.id},
    )
    return {
        "success": True,
        "application_id": app.id,
        "deleted_count": deleted_count,
    }
