"""
Чат по заявкам: сообщения, курсоры прочтения, rate-limit, WS-пейлоады.
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.deps import is_staff
from ..models.application import Application
from ..models.message import ApplicationChatRead, ApplicationMessage
from ..models.user import User
from ..schemas.message import (
    ChatContact,
    ChatThreadResponse,
    MessagePage,
    MessageResponse,
    UnreadSummary,
)
from .application_service import DEFAULT_PERMIT_MESSAGE
from .storage_service import (
    get_app_uploads_dir,
    save_chat_attachment,
    save_chat_upload,
    save_residence_permit_pdf,
)

logger = logging.getLogger("portus.chat")

# user_id -> timestamps of recent sends
_RATE_BUCKETS: Dict[int, Deque[float]] = defaultdict(deque)
CHAT_RATE_LIMIT_PER_MINUTE = settings.CHAT_RATE_LIMIT_PER_MINUTE
CHAT_PAGE_DEFAULT = 50
CHAT_PAGE_MAX = 100


def enforce_chat_rate_limit(user_id: int) -> None:
    from ..core.redis_client import get_redis

    redis = get_redis()
    if redis is not None:
        try:
            key = f"chat:rate:{user_id}"
            pipe = redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, 60, nx=True)
            count, _ = pipe.execute()
            if int(count) > CHAT_RATE_LIMIT_PER_MINUTE:
                raise HTTPException(
                    status_code=429, detail="Too many messages. Please wait a minute"
                )
            return
        except HTTPException:
            raise
        except Exception:
            pass  # fall through to in-process limiter

    now = time.time()
    bucket = _RATE_BUCKETS[user_id]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= CHAT_RATE_LIMIT_PER_MINUTE:
        raise HTTPException(status_code=429, detail="Too many messages. Please wait a minute")
    bucket.append(now)


def message_to_response(msg: ApplicationMessage, sender: User | None) -> MessageResponse:
    return MessageResponse(
        id=msg.id,
        application_id=msg.application_id,
        sender_id=msg.sender_id,
        sender_name=sender.full_name if sender else None,
        sender_role=sender.role if sender else None,
        body=None if msg.deleted_at else msg.body,
        attachment_path=None if msg.deleted_at else msg.attachment_path,
        attachment_name=None if msg.deleted_at else msg.attachment_name,
        attachment_mime=None if msg.deleted_at else msg.attachment_mime,
        attachment_size=None if msg.deleted_at else msg.attachment_size,
        is_permit=bool(msg.is_permit) and not bool(msg.deleted_at),
        created_at=msg.created_at,
        updated_at=msg.updated_at,
        deleted_at=msg.deleted_at,
    )


def ws_chat_message(
    message: ApplicationMessage,
    sender_name: str | None,
    sender_role: str | None,
    app_user_id: int | None,
) -> dict:
    return {
        "type": "CHAT_MESSAGE",
        "data": {
            "id": message.id,
            "application_id": message.application_id,
            "sender_id": message.sender_id,
            "sender_name": sender_name,
            "sender_role": sender_role,
            "body": message.body,
            "attachment_path": message.attachment_path,
            "attachment_name": message.attachment_name,
            "attachment_mime": message.attachment_mime,
            "attachment_size": message.attachment_size,
            "is_permit": message.is_permit,
            "created_at": message.created_at.isoformat() if message.created_at else None,
            "user_id": app_user_id,
            "status": "PERMIT_ISSUED" if message.is_permit else None,
        },
    }


def ws_unread_ping(
    user_id: int,
    application_id: int,
    total_unread: int,
    thread_unread: int | None = None,
) -> dict:
    data = {
        "user_id": user_id,
        "application_id": application_id,
        "total_unread": total_unread,
    }
    if thread_unread is not None:
        data["thread_unread"] = thread_unread
    return {
        "type": "CHAT_UNREAD",
        "data": data,
    }


def ws_chat_message_updated(
    message: ApplicationMessage,
    sender_name: str | None,
    sender_role: str | None,
    app_user_id: int | None,
) -> dict:
    payload = ws_chat_message(message, sender_name, sender_role, app_user_id)
    payload["type"] = "CHAT_MESSAGE_UPDATED"
    return payload


def ws_chat_message_deleted(
    message: ApplicationMessage,
    app_user_id: int | None,
) -> dict:
    return {
        "type": "CHAT_MESSAGE_DELETED",
        "data": {
            "id": message.id,
            "application_id": message.application_id,
            "user_id": app_user_id,
            "deleted_at": message.deleted_at.isoformat() if message.deleted_at else None,
        },
    }


def get_message_or_404(db: Session, app_id: int, message_id: int) -> ApplicationMessage:
    msg = (
        db.query(ApplicationMessage)
        .filter(
            ApplicationMessage.id == message_id,
            ApplicationMessage.application_id == app_id,
        )
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    return msg


def can_mutate_message(user: User, msg: ApplicationMessage) -> bool:
    if is_staff(user):
        return True
    return msg.sender_id == user.id


def update_message(
    db: Session,
    *,
    msg: ApplicationMessage,
    user: User,
    body: str,
) -> ApplicationMessage:
    if msg.deleted_at:
        raise HTTPException(status_code=400, detail="Cannot edit a deleted message")
    if not can_mutate_message(user, msg):
        raise HTTPException(status_code=403, detail="You can only edit your own messages")
    text = (body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message text is required")
    if msg.is_permit:
        raise HTTPException(status_code=400, detail="Residence permit messages cannot be edited")

    msg.body = text
    msg.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(msg)
    return msg


def soft_delete_message(
    db: Session,
    *,
    msg: ApplicationMessage,
    user: User,
) -> ApplicationMessage:
    if msg.deleted_at:
        return msg
    if not can_mutate_message(user, msg):
        raise HTTPException(status_code=403, detail="You can only delete your own messages")

    msg.deleted_at = datetime.now(timezone.utc)
    msg.updated_at = msg.deleted_at
    # Hide content for readers; keep row for audit
    db.commit()
    db.refresh(msg)
    return msg


def _unlink_chat_attachment(attachment_path: str | None) -> None:
    """Remove a chat attachment file from local uploads (if present)."""
    if not attachment_path:
        return
    path = attachment_path.strip()
    if path.startswith("/uploads/"):
        path = path[len("/uploads/") :]
    elif path.startswith("uploads/"):
        path = path[len("uploads/") :]
    abs_path = os.path.normpath(os.path.join(settings.UPLOADS_DIR, path))
    uploads_root = os.path.normpath(settings.UPLOADS_DIR)
    if not abs_path.startswith(uploads_root + os.sep) and abs_path != uploads_root:
        return
    if os.path.isfile(abs_path):
        try:
            os.remove(abs_path)
        except OSError as exc:
            logger.warning("Failed to remove chat attachment %s: %s", abs_path, exc)


def _purge_chat_upload_files(app_id: int) -> None:
    """Delete chat_* files under the application uploads dir (keep other app media)."""
    target_dir = get_app_uploads_dir(app_id)
    if not os.path.isdir(target_dir):
        return
    try:
        for fname in os.listdir(target_dir):
            if not fname.startswith("chat_"):
                continue
            fpath = os.path.join(target_dir, fname)
            if os.path.isfile(fpath):
                try:
                    os.remove(fpath)
                except OSError as exc:
                    logger.warning("Failed to remove chat file %s: %s", fpath, exc)
    except OSError as exc:
        logger.warning("Failed to scan chat uploads for app #%s: %s", app_id, exc)


def clear_thread(
    db: Session,
    *,
    app: Application,
    user: User,
) -> int:
    """Hard-delete the chat: all messages, read cursors, and chat attachment files."""
    if not (is_staff(user) or (app.user_id is not None and app.user_id == user.id)):
        raise HTTPException(status_code=403, detail="You cannot delete this chat")

    paths = [
        row[0]
        for row in (
            db.query(ApplicationMessage.attachment_path)
            .filter(
                ApplicationMessage.application_id == app.id,
                ApplicationMessage.attachment_path.isnot(None),
            )
            .all()
        )
        if row[0]
    ]
    for path in paths:
        _unlink_chat_attachment(path)
    _purge_chat_upload_files(app.id)

    deleted_count = (
        db.query(ApplicationMessage)
        .filter(ApplicationMessage.application_id == app.id)
        .delete(synchronize_session=False)
    )
    # Drop opened-thread cursors so the empty chat disappears from everyone's list
    db.query(ApplicationChatRead).filter(
        ApplicationChatRead.application_id == app.id
    ).delete(synchronize_session=False)
    db.commit()
    return int(deleted_count or 0)


def get_read_cursor(db: Session, application_id: int, user_id: int) -> Optional[ApplicationChatRead]:
    return (
        db.query(ApplicationChatRead)
        .filter(
            ApplicationChatRead.application_id == application_id,
            ApplicationChatRead.user_id == user_id,
        )
        .first()
    )


def ensure_thread_opened(
    db: Session,
    application_id: int,
    user_id: int,
    peer_user_id: int | None = None,
) -> ApplicationChatRead:
    """Persist that the user opened this chat so empty threads survive refresh."""
    row = get_read_cursor(db, application_id, user_id)
    if row:
        if peer_user_id and not row.peer_user_id:
            row.peer_user_id = peer_user_id
            db.commit()
            db.refresh(row)
        return row
    row = ApplicationChatRead(
        application_id=application_id,
        user_id=user_id,
        last_read_message_id=0,
        peer_user_id=peer_user_id,
        last_read_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def unread_count_for_app(db: Session, application_id: int, user_id: int) -> int:
    cursor = get_read_cursor(db, application_id, user_id)
    last_id = cursor.last_read_message_id if cursor else 0
    q = db.query(func.count(ApplicationMessage.id)).filter(
        ApplicationMessage.application_id == application_id,
        ApplicationMessage.deleted_at.is_(None),
        ApplicationMessage.sender_id != user_id,
    )
    if last_id:
        q = q.filter(ApplicationMessage.id > last_id)
    return int(q.scalar() or 0)


def unread_counts_by_app(
    db: Session,
    user: User,
    application_ids: Optional[List[int]] = None,
) -> Dict[int, int]:
    """Batch unread counts for accessible apps (optional id filter)."""
    if application_ids is not None and not application_ids:
        return {}

    cursor_sq = (
        db.query(
            ApplicationChatRead.application_id.label("application_id"),
            func.coalesce(ApplicationChatRead.last_read_message_id, 0).label("last_read"),
        )
        .filter(ApplicationChatRead.user_id == user.id)
        .subquery()
    )

    q = (
        db.query(
            ApplicationMessage.application_id,
            func.count(ApplicationMessage.id),
        )
        .outerjoin(cursor_sq, cursor_sq.c.application_id == ApplicationMessage.application_id)
        .filter(
            ApplicationMessage.deleted_at.is_(None),
            ApplicationMessage.sender_id != user.id,
            ApplicationMessage.id > func.coalesce(cursor_sq.c.last_read, 0),
        )
    )

    if application_ids is not None:
        q = q.filter(ApplicationMessage.application_id.in_(application_ids))
    elif not is_staff(user):
        q = q.filter(ApplicationMessage.application_id.in_(
            db.query(Application.id).filter(Application.user_id == user.id)
        ))

    rows = q.group_by(ApplicationMessage.application_id).all()
    return {int(app_id): int(cnt) for app_id, cnt in rows}


def total_unread(db: Session, user: User) -> int:
    return int(sum(unread_counts_by_app(db, user).values()))


def total_unread_for_users(
    db: Session,
    user_ids: List[int],
) -> Dict[int, int]:
    """Batch total unread for multiple users (WS notify path)."""
    if not user_ids:
        return {}

    users = (
        db.query(User)
        .filter(User.id.in_(user_ids), User.is_active.is_(True))
        .all()
    )
    result: Dict[int, int] = {uid: 0 for uid in user_ids}
    for u in users:
        result[u.id] = total_unread(db, u)
    return result


def mark_read(
    db: Session,
    app: Application,
    user: User,
    message_id: int | None = None,
) -> ApplicationChatRead:
    if message_id is None:
        latest = (
            db.query(ApplicationMessage.id)
            .filter(
                ApplicationMessage.application_id == app.id,
                ApplicationMessage.deleted_at.is_(None),
            )
            .order_by(ApplicationMessage.id.desc())
            .first()
        )
        message_id = latest[0] if latest else 0

    row = get_read_cursor(db, app.id, user.id)
    now = datetime.now(timezone.utc)
    if not row:
        row = ApplicationChatRead(
            application_id=app.id,
            user_id=user.id,
            last_read_message_id=message_id,
            last_read_at=now,
        )
        db.add(row)
    else:
        current = row.last_read_message_id or 0
        if message_id >= current:
            row.last_read_message_id = message_id
            row.last_read_at = now
    db.commit()
    db.refresh(row)
    return row


def peer_last_read_message_id(
    db: Session,
    *,
    app: Application,
    viewer: User,
) -> int:
    """
    Read cursor of the counterpart for ticks:
    - staff → driver's cursor
    - driver → assigned peer manager, else max among staff readers
    """
    if is_staff(viewer):
        if not app.user_id:
            return 0
        row = get_read_cursor(db, app.id, app.user_id)
        return int(row.last_read_message_id or 0) if row else 0

    own = get_read_cursor(db, app.id, viewer.id)
    if own and own.peer_user_id:
        row = get_read_cursor(db, app.id, own.peer_user_id)
        return int(row.last_read_message_id or 0) if row else 0

    staff_ids = [
        int(uid)
        for (uid,) in db.query(User.id)
        .filter(User.role.in_(("hr", "admin")), User.is_active.is_(True))
        .all()
    ]
    if not staff_ids:
        return 0
    rows = (
        db.query(ApplicationChatRead.last_read_message_id)
        .filter(
            ApplicationChatRead.application_id == app.id,
            ApplicationChatRead.user_id.in_(staff_ids),
        )
        .all()
    )
    return max((int(r[0] or 0) for r in rows), default=0)


def ws_chat_read(
    *,
    application_id: int,
    reader_id: int,
    last_read_message_id: int,
    app_user_id: int | None,
) -> dict:
    return {
        "type": "CHAT_READ",
        "data": {
            "application_id": application_id,
            "reader_id": reader_id,
            "last_read_message_id": last_read_message_id,
            "user_id": app_user_id,
        },
    }


def ws_chat_typing(
    *,
    application_id: int,
    user_id: int,
    is_typing: bool,
    app_user_id: int | None,
) -> dict:
    return {
        "type": "CHAT_TYPING",
        "data": {
            "application_id": application_id,
            "user_id": user_id,
            "is_typing": bool(is_typing),
            "app_user_id": app_user_id,
        },
    }


# Cheap per-user guard before DB (blocks rotating application_id / stop floods)
_TYPING_USER_BUCKETS: Dict[int, Deque[float]] = defaultdict(deque)
TYPING_USER_RATE_PER_MINUTE = 60

# After access OK: dedupe heartbeats / redundant stops
# (user_id, application_id) -> (monotonic_ts, last_emitted_is_typing)
_TYPING_LAST_EMIT: Dict[Tuple[int, int], Tuple[float, bool]] = {}
_TYPING_ACTIVE: Dict[int, set[int]] = defaultdict(set)
TYPING_HEARTBEAT_SECONDS = 2.0
TYPING_STATE_TTL_SECONDS = 45.0


def _prune_typing_state(now: float | None = None) -> None:
    """Drop stale emit/active entries so long-lived workers do not grow forever."""
    ts = time.monotonic() if now is None else now
    stale_keys = [
        key
        for key, (emitted_at, _) in _TYPING_LAST_EMIT.items()
        if ts - emitted_at > TYPING_STATE_TTL_SECONDS
    ]
    for key in stale_keys:
        _TYPING_LAST_EMIT.pop(key, None)
        uid, app_id = key
        active = _TYPING_ACTIVE.get(uid)
        if active:
            active.discard(app_id)
            if not active:
                _TYPING_ACTIVE.pop(uid, None)


def reset_typing_state_for_tests() -> None:
    _TYPING_USER_BUCKETS.clear()
    _TYPING_LAST_EMIT.clear()
    _TYPING_ACTIVE.clear()


def allow_typing_request(user_id: int) -> bool:
    """Per-user rate limit for any CHAT_TYPING frame (true or false), before DB."""
    from ..core.redis_client import get_redis

    redis = get_redis()
    if redis is not None:
        try:
            key = f"chat:typing:rate:{user_id}"
            pipe = redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, 60, nx=True)
            count, _ = pipe.execute()
            return int(count) <= TYPING_USER_RATE_PER_MINUTE
        except Exception:
            pass

    now = time.time()
    bucket = _TYPING_USER_BUCKETS[user_id]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= TYPING_USER_RATE_PER_MINUTE:
        return False
    bucket.append(now)
    return True


def should_fanout_typing(user_id: int, application_id: int, is_typing: bool) -> bool:
    """
    After ACL succeeds: emit heartbeats at most every TYPING_HEARTBEAT_SECONDS,
    skip redundant stops, track active typing for disconnect cleanup.
    """
    now = time.monotonic()
    _prune_typing_state(now)
    key = (user_id, application_id)
    last = _TYPING_LAST_EMIT.get(key)

    if is_typing:
        if last is not None and last[1] is True and (now - last[0]) < TYPING_HEARTBEAT_SECONDS:
            return False
        _TYPING_LAST_EMIT[key] = (now, True)
        _TYPING_ACTIVE[user_id].add(application_id)
        return True

    # stop
    was_active = application_id in _TYPING_ACTIVE.get(user_id, set())
    last_was_true = last is not None and last[1] is True
    _TYPING_ACTIVE.get(user_id, set()).discard(application_id)
    if user_id in _TYPING_ACTIVE and not _TYPING_ACTIVE[user_id]:
        _TYPING_ACTIVE.pop(user_id, None)
    if not was_active and not last_was_true:
        return False
    _TYPING_LAST_EMIT[key] = (now, False)
    return True


def pop_active_typing_apps(user_id: int) -> list[int]:
    """Take application ids this user was typing in (for disconnect cleanup)."""
    apps = sorted(_TYPING_ACTIVE.pop(user_id, set()))
    for app_id in apps:
        _TYPING_LAST_EMIT.pop((user_id, app_id), None)
    return apps


def list_messages_page(
    db: Session,
    app_id: int,
    *,
    viewer: User,
    app: Application,
    before_id: int | None = None,
    limit: int = CHAT_PAGE_DEFAULT,
) -> MessagePage:
    limit = max(1, min(limit, CHAT_PAGE_MAX))
    # Soft-deleted rows stay in history as placeholders
    q = (
        db.query(ApplicationMessage, User)
        .outerjoin(User, User.id == ApplicationMessage.sender_id)
        .filter(ApplicationMessage.application_id == app_id)
    )
    if before_id:
        q = q.filter(ApplicationMessage.id < before_id)

    rows = (
        q.order_by(ApplicationMessage.id.desc())
        .limit(limit + 1)
        .all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    rows.reverse()  # chronological for UI
    items = [message_to_response(msg, sender) for msg, sender in rows]
    next_before = items[0].id if has_more and items else None
    return MessagePage(
        items=items,
        has_more=has_more,
        next_before_id=next_before,
        peer_last_read_message_id=peer_last_read_message_id(db, app=app, viewer=viewer),
    )


def _message_preview(msg: ApplicationMessage) -> str | None:
    if msg.body:
        return msg.body[:160]
    if msg.attachment_name:
        return f"📎 {msg.attachment_name}"
    if msg.attachment_path:
        return "📎 Attachment"
    return None


def _latest_own_application(db: Session, user: User) -> Application | None:
    return (
        db.query(Application)
        .filter(Application.user_id == user.id)
        .order_by(Application.id.desc())
        .first()
    )


def build_threads(db: Session, user: User) -> List[ChatThreadResponse]:
    """
    Chat list =
      - staff: applications with messages OR empty chats the manager opened
      - driver: always their latest application support thread (no contact picker)
    """
    latest_ids_sq = (
        db.query(
            ApplicationMessage.application_id.label("application_id"),
            func.max(ApplicationMessage.id).label("max_id"),
        )
        .filter(ApplicationMessage.deleted_at.is_(None))
        .group_by(ApplicationMessage.application_id)
        .subquery()
    )

    with_messages_q = db.query(Application.id).join(
        latest_ids_sq, latest_ids_sq.c.application_id == Application.id
    )
    if not is_staff(user):
        with_messages_q = with_messages_q.filter(Application.user_id == user.id)

    opened_q = (
        db.query(ApplicationChatRead.application_id)
        .join(Application, Application.id == ApplicationChatRead.application_id)
        .filter(ApplicationChatRead.user_id == user.id)
    )
    if not is_staff(user):
        opened_q = opened_q.filter(Application.user_id == user.id)

    app_ids = {
        int(row[0])
        for row in with_messages_q.all()
    } | {
        int(row[0])
        for row in opened_q.all()
    }

    # Drivers always have one support chat on their latest application
    if not is_staff(user):
        own_app = _latest_own_application(db, user)
        if own_app:
            ensure_thread_opened(db, own_app.id, user.id)
            app_ids.add(own_app.id)

    if not app_ids:
        return []

    apps = (
        db.query(Application)
        .filter(Application.id.in_(app_ids))
        .all()
    )
    apps_by_id = {app.id: app for app in apps}

    last_rows = (
        db.query(ApplicationMessage, User)
        .outerjoin(User, User.id == ApplicationMessage.sender_id)
        .join(latest_ids_sq, latest_ids_sq.c.max_id == ApplicationMessage.id)
        .filter(ApplicationMessage.application_id.in_(app_ids))
        .all()
    )
    last_by_app: Dict[int, tuple[ApplicationMessage, User | None]] = {
        msg.application_id: (msg, sender) for msg, sender in last_rows
    }

    # Peer contacts saved when the user opened the chat
    peer_rows = (
        db.query(ApplicationChatRead)
        .filter(
            ApplicationChatRead.user_id == user.id,
            ApplicationChatRead.application_id.in_(app_ids),
        )
        .all()
    )
    peer_id_by_app = {
        row.application_id: row.peer_user_id
        for row in peer_rows
        if row.peer_user_id
    }
    # Applicant account owners (form full_name can differ from User.full_name)
    applicant_ids = {
        app.user_id for app in apps_by_id.values() if app.user_id
    }
    users_by_id: Dict[int, User] = {}
    load_ids = set(peer_id_by_app.values()) | applicant_ids
    if load_ids:
        for u in db.query(User).filter(User.id.in_(load_ids)).all():
            users_by_id[u.id] = u

    unread_map = unread_counts_by_app(db, user, list(app_ids))
    staff_viewer = is_staff(user)

    threads: List[ChatThreadResponse] = []
    for app_id in app_ids:
        app = apps_by_id.get(app_id)
        if not app:
            continue
        last_pair = last_by_app.get(app_id)
        last_msg = last_pair[0] if last_pair else None
        last_sender = last_pair[1] if last_pair else None

        # Always show the other person (account name), never the viewer's own name.
        # Application.full_name can be stale/wrong vs User.full_name.
        if staff_viewer:
            peer = users_by_id.get(peer_id_by_app.get(app_id) or 0)
            if peer is None and app.user_id:
                peer = users_by_id.get(app.user_id)
            if peer is None and last_sender is not None and last_sender.id != user.id:
                peer = last_sender
            display_name = (peer.full_name if peer else None) or app.full_name
            display_email = (peer.email if peer else None) or app.email
            display_phone = (peer.phone if peer else None) or app.phone
        else:
            peer = users_by_id.get(peer_id_by_app.get(app_id) or 0)
            if peer is None and last_sender is not None and last_sender.id != user.id:
                peer = last_sender
            if peer is None:
                other = (
                    db.query(User)
                    .join(ApplicationMessage, ApplicationMessage.sender_id == User.id)
                    .filter(
                        ApplicationMessage.application_id == app_id,
                        ApplicationMessage.deleted_at.is_(None),
                        ApplicationMessage.sender_id != user.id,
                    )
                    .order_by(ApplicationMessage.id.desc())
                    .first()
                )
                peer = other
            display_name = peer.full_name if peer else None
            display_email = peer.email if peer else None
            display_phone = peer.phone if peer else None

        threads.append(
            ChatThreadResponse(
                application_id=app.id,
                tracking_number=app.tracking_number,
                full_name=display_name,
                email=display_email,
                phone=display_phone,
                status=app.status,
                unread_count=unread_map.get(app.id, 0),
                last_message_id=last_msg.id if last_msg else None,
                last_message_body=_message_preview(last_msg) if last_msg else None,
                last_message_at=last_msg.created_at if last_msg else None,
                last_sender_id=last_msg.sender_id if last_msg else None,
                last_sender_role=last_sender.role if last_sender else None,
            )
        )

    def _sort_key(t: ChatThreadResponse):
        ts = t.last_message_at
        if ts is None:
            # Keep newly opened empty chats near the top
            return (1, datetime.max)
        if ts.tzinfo is not None:
            ts = ts.replace(tzinfo=None)
        return (1, ts)

    threads.sort(key=_sort_key, reverse=True)
    return threads


def unread_summary(db: Session, user: User) -> UnreadSummary:
    threads = [t for t in build_threads(db, user) if t.unread_count > 0]
    return UnreadSummary(
        total_unread=sum(t.unread_count for t in threads),
        threads=threads,
    )


def list_contacts(db: Session, user: User) -> List[ChatContact]:
    """Managers only: drivers available to open from the inbox."""
    if not is_staff(user):
        raise HTTPException(
            status_code=403,
            detail="Only managers can browse chat contacts",
        )

    latest_app_sq = (
        db.query(
            Application.user_id.label("user_id"),
            func.max(Application.id).label("max_app_id"),
        )
        .filter(Application.user_id.isnot(None))
        .group_by(Application.user_id)
        .subquery()
    )
    active_chat_sq = (
        db.query(ApplicationMessage.application_id)
        .filter(ApplicationMessage.deleted_at.is_(None))
        .distinct()
        .subquery()
    )
    rows = (
        db.query(User, Application, active_chat_sq.c.application_id)
        .join(latest_app_sq, latest_app_sq.c.user_id == User.id)
        .join(Application, Application.id == latest_app_sq.c.max_app_id)
        .outerjoin(
            active_chat_sq,
            active_chat_sq.c.application_id == Application.id,
        )
        .filter(User.role == "user", User.is_active.is_(True))
        .order_by(User.full_name.asc())
        .all()
    )
    return [
        ChatContact(
            user_id=driver.id,
            full_name=driver.full_name,
            email=driver.email,
            phone=driver.phone,
            role=driver.role,
            application_id=app.id,
            tracking_number=app.tracking_number,
            application_status=app.status,
            has_active_chat=active_id is not None,
        )
        for driver, app, active_id in rows
    ]


def open_thread_for_user(
    db: Session,
    *,
    current: User,
    target_user_id: int,
    application_id: int | None = None,
) -> ChatThreadResponse:
    """Managers only: open (possibly empty) chat with a driver."""
    if not is_staff(current):
        raise HTTPException(
            status_code=403,
            detail="Drivers use a single support chat; managers open contacts from the inbox",
        )

    target = db.query(User).filter(User.id == target_user_id, User.is_active.is_(True)).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.role != "user":
        raise HTTPException(status_code=400, detail="Select a driver to start a chat")

    q = db.query(Application).filter(Application.user_id == target.id)
    if application_id is not None:
        q = q.filter(Application.id == application_id)
    app = q.order_by(Application.id.desc()).first()
    if not app:
        raise HTTPException(status_code=404, detail="No application found for this user")

    # Remember driver as peer for the manager list title (assignment happens on first reply)
    ensure_thread_opened(db, app.id, current.id, peer_user_id=target.id)

    last_msg = (
        db.query(ApplicationMessage)
        .filter(
            ApplicationMessage.application_id == app.id,
            ApplicationMessage.deleted_at.is_(None),
        )
        .order_by(ApplicationMessage.id.desc())
        .first()
    )
    last_sender = None
    if last_msg and last_msg.sender_id:
        last_sender = db.query(User).filter(User.id == last_msg.sender_id).first()

    display_name = target.full_name or app.full_name
    display_email = target.email or app.email
    display_phone = target.phone or app.phone

    return ChatThreadResponse(
        application_id=app.id,
        tracking_number=app.tracking_number,
        full_name=display_name,
        email=display_email,
        phone=display_phone,
        status=app.status,
        unread_count=unread_count_for_app(db, app.id, current.id),
        last_message_id=last_msg.id if last_msg else None,
        last_message_body=_message_preview(last_msg) if last_msg else None,
        last_message_at=last_msg.created_at if last_msg else None,
        last_sender_id=last_msg.sender_id if last_msg else None,
        last_sender_role=last_sender.role if last_sender else None,
    )


def _bind_first_responder_peer(
    db: Session,
    *,
    app: Application,
    staff: User,
) -> None:
    """First manager message on a thread becomes the driver's assigned contact."""
    if not app.user_id or app.user_id == staff.id:
        return
    driver_row = get_read_cursor(db, app.id, app.user_id)
    if driver_row:
        if not driver_row.peer_user_id:
            driver_row.peer_user_id = staff.id
    else:
        db.add(
            ApplicationChatRead(
                application_id=app.id,
                user_id=app.user_id,
                last_read_message_id=0,
                peer_user_id=staff.id,
                last_read_at=datetime.now(timezone.utc),
            )
        )
    staff_row = get_read_cursor(db, app.id, staff.id)
    if staff_row and not staff_row.peer_user_id:
        staff_row.peer_user_id = app.user_id



def create_message(
    db: Session,
    *,
    app: Application,
    user: User,
    body: str | None,
    file_base64: str | None = None,
    file_bytes: bytes | None = None,
    file_mime: str | None = None,
    file_name: str | None = None,
    issue_permit: bool = False,
) -> Tuple[ApplicationMessage, Application]:
    enforce_chat_rate_limit(user.id)

    text = (body or "").strip() or None
    has_file = bool(file_base64) or bool(file_bytes)
    if not text and not has_file:
        raise HTTPException(status_code=400, detail="Message text or attachment is required")

    if issue_permit and not is_staff(user):
        raise HTTPException(
            status_code=403,
            detail="Only managers or administrators can issue a residence permit",
        )
    if issue_permit and app.status == "CANCELLED":
        raise HTTPException(
            status_code=400,
            detail="Cannot issue a residence permit for a cancelled application",
        )

    attachment_path = None
    attachment_mime = None
    attachment_size = None
    attachment_name = (file_name or "").strip() or None

    if file_bytes is not None:
        saved = save_chat_upload(app.id, file_bytes, file_mime or "application/octet-stream")
        if not saved:
            raise HTTPException(
                status_code=400,
                detail="Invalid attachment. Allowed: JPEG, PNG, WebP, PDF",
            )
        attachment_path, attachment_mime, attachment_size = saved
    elif file_base64:
        saved_b64 = save_chat_attachment(app.id, file_base64.strip())
        if not saved_b64:
            raise HTTPException(
                status_code=400,
                detail="Invalid attachment. Allowed: JPEG, PNG, WebP, PDF",
            )
        attachment_path, attachment_mime = saved_b64
        attachment_size = None

    if issue_permit:
        if not attachment_path or attachment_mime != "application/pdf":
            raise HTTPException(
                status_code=400,
                detail="Issuing a residence permit requires a PDF attachment",
            )
        if file_base64:
            permit_copy = save_residence_permit_pdf(app.id, file_base64.strip())
        else:
            # re-save bytes under stable residence_permit key
            from .storage_service import save_bytes_as_key
            permit_copy = save_bytes_as_key(
                app.id, file_bytes or b"", "residence_permit", "application/pdf"
            )
        if not permit_copy:
            raise HTTPException(status_code=400, detail="Failed to save residence permit PDF")
        if not text:
            text = DEFAULT_PERMIT_MESSAGE
        app.residence_permit_pdf = permit_copy
        app.residence_permit_message = text
        app.residence_permit_issued_at = datetime.now(timezone.utc)
        app.status = "PERMIT_ISSUED"
        app.cancelled_at = None

    msg = ApplicationMessage(
        application_id=app.id,
        sender_id=user.id,
        body=text,
        attachment_path=attachment_path,
        attachment_name=attachment_name,
        attachment_mime=attachment_mime,
        attachment_size=attachment_size,
        is_permit=issue_permit,
    )
    db.add(msg)
    db.flush()

    # Sender auto-reads up to this message (same transaction)
    now = datetime.now(timezone.utc)
    cursor = get_read_cursor(db, app.id, user.id)
    if not cursor:
        db.add(
            ApplicationChatRead(
                application_id=app.id,
                user_id=user.id,
                last_read_message_id=msg.id,
                last_read_at=now,
                peer_user_id=app.user_id if is_staff(user) and app.user_id else None,
            )
        )
    else:
        cursor.last_read_message_id = msg.id
        cursor.last_read_at = now

    # First manager reply assigns that manager as the driver's contact
    if is_staff(user):
        _bind_first_responder_peer(db, app=app, staff=user)

    db.commit()
    db.refresh(msg)
    db.refresh(app)
    return msg, app
