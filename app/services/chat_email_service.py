"""
Email offline counterpart when a new chat message arrives.
"""
from __future__ import annotations

import html
import logging
from typing import List

from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.deps import is_staff
from ..core.redis_client import get_redis
from ..core.websocket import ws_manager
from ..models.application import Application
from ..models.message import ApplicationMessage
from ..models.user import User
from .email_service import send_email, smtp_configured

logger = logging.getLogger("portus.chat_email")


def _throttle_allows(recipient_id: int, application_id: int) -> bool:
    """Return True if we should send (not throttled). Marks throttle key when allowed."""
    minutes = max(1, settings.CHAT_EMAIL_THROTTLE_MINUTES)
    key = f"portus:chat_mail:{recipient_id}:{application_id}"
    redis = get_redis()
    if redis is not None:
        try:
            # SET NX + EX — first sender wins the window
            ok = redis.set(key, "1", nx=True, ex=minutes * 60)
            return bool(ok)
        except Exception as exc:
            logger.warning("Throttle Redis failed: %s", exc)

    # In-process fallback (per worker)
    import time

    now = time.time()
    bucket = getattr(_throttle_allows, "_mem", None)
    if bucket is None:
        bucket = {}
        setattr(_throttle_allows, "_mem", bucket)
    prev = bucket.get(key, 0)
    if now - prev < minutes * 60:
        return False
    bucket[key] = now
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
        # Driver wrote → notify offline manager/admin staff
        staff_users = (
            db.query(User)
            .filter(User.role.in_(("hr", "admin")), User.is_active.is_(True))
            .all()
        )
        for staff in staff_users:
            if staff.id == sender.id:
                continue
            if not ws_manager.is_user_online(staff.id):
                recipients.append(staff)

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
    app_label = app.full_name or f"#{app.id}"

    sent = 0
    for user in recipients:
        if not _throttle_allows(user.id, app.id):
            logger.info(
                "Skip chat email (throttle) user=%s app=%s", user.id, app.id
            )
            continue

        subject = f"{sender_name}: новое сообщение — {app_label}"
        text_body = (
            f"Здравствуйте, {user.full_name}!\n\n"
            f"Вам написал(а) {sender_name} "
            f"по заявке #{app.id} ({app_label}).\n\n"
            f"Сообщение:\n{preview}\n\n"
            f"Открыть чат: {chat_url}\n\n"
            f"— {sender_name} · PORTUS\n"
        )
        safe_preview = html.escape(preview).replace("\n", "<br/>")
        html_body = f"""\
<html><body style="font-family:sans-serif;line-height:1.5;color:#0f172a">
  <p>Здравствуйте, <strong>{html.escape(user.full_name or '')}</strong>!</p>
  <p>Вам написал(а) <strong>{html.escape(sender_name)}</strong>
     по заявке <strong>#{app.id}</strong>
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
