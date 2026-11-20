"""
Email offline counterpart when a new chat message arrives.
"""
from __future__ import annotations

import html
import logging
import time
from typing import Dict, List

from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.deps import is_staff
from ..core.redis_client import get_redis
from ..core.websocket import ws_manager
from ..models.application import Application
from ..models.message import ApplicationChatRead, ApplicationMessage
from ..models.user import User
from .email_service import send_email, smtp_configured

logger = logging.getLogger("portus.chat_email")

# In-process throttle fallback: key -> last_sent_monotonic
_THROTTLE_MEM: Dict[str, float] = {}
# Cap unassigned-thread fanout (driver wrote, no peer yet)
_UNASSIGNED_STAFF_EMAIL_LIMIT = 1


def _throttle_allows(recipient_id: int, application_id: int) -> bool:
    """Return True if we should send (not throttled). Marks throttle key when allowed."""
    minutes = max(1, settings.CHAT_EMAIL_THROTTLE_MINUTES)
    window = minutes * 60
    key = f"portus:chat_mail:{recipient_id}:{application_id}"
    redis = get_redis()
    if redis is not None:
        try:
            # SET NX + EX — first sender wins the window
            ok = redis.set(key, "1", nx=True, ex=window)
            return bool(ok)
        except Exception as exc:
            logger.warning("Throttle Redis failed: %s", exc)

    now = time.monotonic()
    # Drop expired entries so long-lived workers do not grow forever
    stale = [k for k, ts in _THROTTLE_MEM.items() if now - ts >= window]
    for k in stale:
        _THROTTLE_MEM.pop(k, None)

    prev = _THROTTLE_MEM.get(key)
    if prev is not None and now - prev < window:
        return False
    _THROTTLE_MEM[key] = now
    return True


def _preview(msg: ApplicationMessage) -> str:
    if msg.body and msg.body.strip():
        text = msg.body.strip()
        return text if len(text) <= 280 else text[:277] + "..."
    if msg.attachment_name:
        return f"Attachment: {msg.attachment_name}"
    if msg.attachment_path:
        return "Attachment"
    if msg.is_permit:
        return "Residence permit issued"
    return "New message"


def _driver_peer_user_id(db: Session, app: Application, driver_id: int) -> int | None:
    """Bound manager for this support thread, if any."""
    row = (
        db.query(ApplicationChatRead)
        .filter(
            ApplicationChatRead.application_id == app.id,
            ApplicationChatRead.user_id == driver_id,
        )
        .first()
    )
    if row and row.peer_user_id:
        return int(row.peer_user_id)
    return None


def _resolve_offline_recipients(
    db: Session,
    *,
    app: Application,
    sender: User,
) -> List[User]:
    recipients: List[User] = []

    if is_staff(sender):
        # Manager/admin wrote → notify driver (application owner)
        if app.user_id and app.user_id != sender.id:
            owner = (
                db.query(User)
                .filter(User.id == app.user_id, User.is_active.is_(True))
                .first()
            )
            if owner and not ws_manager.is_user_online(owner.id):
                recipients.append(owner)
    else:
        # Driver wrote → prefer assigned peer manager only
        peer_id = _driver_peer_user_id(db, app, sender.id)
        if peer_id:
            peer = (
                db.query(User)
                .filter(User.id == peer_id, User.is_active.is_(True))
                .first()
            )
            if peer and peer.id != sender.id and not ws_manager.is_user_online(peer.id):
                recipients.append(peer)
            return recipients

        # Unassigned thread: notify at most one offline staff (hr first, then admin)
        staff_users = (
            db.query(User)
            .filter(User.role.in_(("hr", "admin")), User.is_active.is_(True))
            .order_by(User.id.asc())
            .all()
        )
        staff_ordered = [u for u in staff_users if u.role == "hr"] + [
            u for u in staff_users if u.role == "admin"
        ]
        for staff in staff_ordered:
            if staff.id == sender.id:
                continue
            if ws_manager.is_user_online(staff.id):
                continue
            recipients.append(staff)
            if len(recipients) >= _UNASSIGNED_STAFF_EMAIL_LIMIT:
                break

    return recipients


def notify_offline_recipients_by_email(
    db: Session,
    *,
    msg: ApplicationMessage,
    app: Application,
    sender: User,
) -> int:
    """Send email to offline chat counterparts. Returns number of emails attempted."""
    if not smtp_configured():
        return 0

    recipients = _resolve_offline_recipients(db, app=app, sender=sender)
    if not recipients:
        return 0

    preview = _preview(msg)
    chat_url = f"{settings.FRONTEND_URL}/"
    sender_name = (sender.full_name or "").strip() or sender.email
    # Inbox "From" shows the real person (manager/driver), mailbox stays SMTP_FROM
    from_display = sender_name
    tracking = (app.tracking_number or "").strip() or f"#{app.id}"
    app_label = app.full_name or tracking

    sent = 0
    for user in recipients:
        if not _throttle_allows(user.id, app.id):
            logger.info(
                "Skip chat email (throttle) user=%s app=%s", user.id, app.id
            )
            continue

        subject = f"{sender_name}: новое сообщение — {tracking}"
        text_body = (
            f"Здравствуйте, {user.full_name}!\n\n"
            f"Вам написал(а) {sender_name} "
            f"по делу {tracking} ({app_label}).\n\n"
            f"Сообщение:\n{preview}\n\n"
            f"Открыть чат: {chat_url}\n\n"
            f"— {sender_name} · PORTUS\n"
        )
        safe_preview = html.escape(preview).replace("\n", "<br/>")
        html_body = f"""\
<html><body style="font-family:sans-serif;line-height:1.5;color:#0f172a">
  <p>Здравствуйте, <strong>{html.escape(user.full_name or '')}</strong>!</p>
  <p>Вам написал(а) <strong>{html.escape(sender_name)}</strong>
     по делу <strong>{html.escape(tracking)}</strong>
     ({html.escape(app_label)}).</p>
  <blockquote style="margin:16px 0;padding:12px 16px;background:#f8fafc;border-left:4px solid #1e3a8a">
    {safe_preview}
  </blockquote>
  <p><a href="{html.escape(chat_url)}" style="color:#1e3a8a">Открыть чат PORTUS</a></p>
  <p style="color:#64748b;font-size:12px">— {html.escape(sender_name)} · PORTUS</p>
</body></html>
"""
        if send_email(
            to=user.email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            from_name=from_display,
        ):
            sent += 1

    return sent


def run_offline_chat_email_job(msg_id: int, app_id: int, sender_id: int) -> None:
    """
    Background-safe entry: opens its own DB session so SMTP never touches the
    request session / event loop thread.
    """
    from ..core.database import SessionLocal

    db = SessionLocal()
    try:
        msg = db.query(ApplicationMessage).filter(ApplicationMessage.id == msg_id).first()
        app = db.query(Application).filter(Application.id == app_id).first()
        sender = db.query(User).filter(User.id == sender_id).first()
        if not msg or not app or not sender:
            return
        notify_offline_recipients_by_email(db, msg=msg, app=app, sender=sender)
    except Exception:
        logger.exception(
            "Offline chat email job failed msg=%s app=%s sender=%s",
            msg_id,
            app_id,
            sender_id,
        )
    finally:
        db.close()
