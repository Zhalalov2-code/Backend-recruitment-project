"""
Chat API: ACL, send message, unread/mark-read.
Run: .venv/bin/pytest tests/test_chat.py -q
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, engine, get_db
from app.core.security import create_access_token, hash_password
from app.models import Base, User, Application
from app.main import app


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db: Session):
    def _override():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _make_user(db: Session, *, email: str, role: str = "user") -> User:
    user = User(
        email=email,
        firebase_uid=f"fb_{email}",
        email_verified=True,
        full_name=email.split("@")[0],
        hashed_password=hash_password("x"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _token(user: User) -> str:
    return create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name,
            "firebase_uid": user.firebase_uid,
            "email_verified": True,
        },
        expires_delta=timedelta(minutes=30),
    )


def _make_app(db: Session, owner: User) -> Application:
    row = Application(
        user_id=owner.id,
        full_name=owner.full_name,
        email=owner.email,
        phone="+37060000000",
        status="NEW",
        signature_data="x" * 60,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_chat_requires_auth(client: TestClient):
    assert client.get("/api/v1/chat/threads").status_code == 401


def test_driver_cannot_see_foreign_thread_messages(client: TestClient, db: Session):
    owner = _make_user(db, email="owner@test.com")
    stranger = _make_user(db, email="stranger@test.com")
    app_row = _make_app(db, owner)

    res = client.get(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(stranger)}"},
    )
    assert res.status_code == 403


def test_hr_can_message_and_driver_sees_unread(client: TestClient, db: Session):
    driver = _make_user(db, email="driver@test.com")
    hr = _make_user(db, email="hr@test.com", role="hr")
    app_row = _make_app(db, driver)

    send = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"body": "Please upload passport photo"},
    )
    assert send.status_code == 200, send.text
    assert send.json()["body"] == "Please upload passport photo"

    unread = client.get(
        "/api/v1/chat/unread",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert unread.status_code == 200
    assert unread.json()["total_unread"] >= 1

    read = client.post(
        f"/api/v1/chat/threads/{app_row.id}/read",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={},
    )
    assert read.status_code == 200
    assert read.json()["total_unread"] == 0

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine
    assert mine[0]["unread_count"] == 0


def test_user_cannot_issue_permit(client: TestClient, db: Session):
    driver = _make_user(db, email="driver2@test.com")
    app_row = _make_app(db, driver)
    # tiny fake pdf data-url rejected / forbidden issue
    res = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={
            "body": "my permit",
            "issue_permit": True,
            "file_base64": "data:application/pdf;base64,aaa",
            "file_name": "x.pdf",
        },
    )
    assert res.status_code == 403


def test_offline_recipient_gets_email_notification(client: TestClient, db: Session, monkeypatch):
    driver = _make_user(db, email="driver-mail@test.com")
    hr = _make_user(db, email="hr-mail@test.com", role="hr")
    app_row = _make_app(db, driver)

    sent: list[dict] = []

    monkeypatch.setattr(
        "app.services.chat_email_service.smtp_configured",
        lambda: True,
    )
    monkeypatch.setattr(
        "app.services.chat_email_service.ws_manager.is_user_online",
        lambda _uid: False,
    )
    monkeypatch.setattr(
        "app.services.chat_email_service.send_email",
        lambda **kwargs: sent.append(kwargs) or True,
    )
    # Avoid throttle flakiness across runs
    monkeypatch.setattr(
        "app.services.chat_email_service._throttle_allows",
        lambda *_a, **_k: True,
    )

    res = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"body": "Please check documents"},
    )
    assert res.status_code == 200
    assert sent, "expected offline email to driver"
    assert sent[0]["to"] == driver.email
    assert "Please check documents" in sent[0]["text_body"]


def test_driver_message_emails_only_one_unassigned_staff(
    client: TestClient, db: Session, monkeypatch
):
    from app.services import chat_email_service

    driver = _make_user(db, email="driver-mail2@test.com")
    hr1 = _make_user(db, email="hr1-mail@test.com", role="hr")
    _make_user(db, email="hr2-mail@test.com", role="hr")
    _make_user(db, email="admin-mail@test.com", role="admin")
    app_row = _make_app(db, driver)

    sent: list[dict] = []
    monkeypatch.setattr(chat_email_service, "smtp_configured", lambda: True)
    monkeypatch.setattr(
        chat_email_service.ws_manager, "is_user_online", lambda _uid: False
    )
    monkeypatch.setattr(
        chat_email_service,
        "send_email",
        lambda **kwargs: sent.append(kwargs) or True,
    )
    monkeypatch.setattr(chat_email_service, "_throttle_allows", lambda *_a, **_k: True)

    res = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"body": "Need help"},
    )
    assert res.status_code == 200
    assert len(sent) == 1
    assert sent[0]["to"] == hr1.email


def test_driver_message_emails_assigned_peer_only(
    client: TestClient, db: Session, monkeypatch
):
    from app.models.message import ApplicationChatRead
    from app.services import chat_email_service

    driver = _make_user(db, email="driver-peer-mail@test.com")
    peer = _make_user(db, email="hr-peer-mail@test.com", role="hr")
    _make_user(db, email="hr-other-mail@test.com", role="hr")
    app_row = _make_app(db, driver)
    db.add(
        ApplicationChatRead(
            application_id=app_row.id,
            user_id=driver.id,
            peer_user_id=peer.id,
            last_read_message_id=None,
        )
    )
    db.commit()

    sent: list[dict] = []
    monkeypatch.setattr(chat_email_service, "smtp_configured", lambda: True)
    monkeypatch.setattr(
        chat_email_service.ws_manager, "is_user_online", lambda _uid: False
    )
    monkeypatch.setattr(
        chat_email_service,
        "send_email",
        lambda **kwargs: sent.append(kwargs) or True,
    )
    monkeypatch.setattr(chat_email_service, "_throttle_allows", lambda *_a, **_k: True)

    res = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"body": "Only peer"},
    )
    assert res.status_code == 200
    assert len(sent) == 1
    assert sent[0]["to"] == peer.email


def test_message_crud_update_and_delete(client: TestClient, db: Session):
    driver = _make_user(db, email="driver3@test.com")
    app_row = _make_app(db, driver)
    headers = {"Authorization": f"Bearer {_token(driver)}"}

    created = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers=headers,
        json={"body": "hello"},
    )
    assert created.status_code == 200
    msg_id = created.json()["id"]

    got = client.get(
        f"/api/v1/chat/threads/{app_row.id}/messages/{msg_id}",
        headers=headers,
    )
    assert got.status_code == 200
    assert got.json()["body"] == "hello"

    updated = client.patch(
        f"/api/v1/chat/threads/{app_row.id}/messages/{msg_id}",
        headers=headers,
        json={"body": "hello edited"},
    )
    assert updated.status_code == 200
    assert updated.json()["body"] == "hello edited"
    assert updated.json()["updated_at"] is not None

    deleted = client.delete(
        f"/api/v1/chat/threads/{app_row.id}/messages/{msg_id}",
        headers=headers,
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert deleted.json()["body"] is None


def test_staff_open_thread_shows_contact_user_name_not_form_name(
    client: TestClient, db: Session
):
    """Application.full_name can differ from the driver's account — list must use contact."""
    driver = _make_user(db, email="driver.peer@test.com")
    driver.full_name = "Driver Account"
    db.commit()
    hr = _make_user(db, email="hr.peer@test.com", role="hr")
    hr.full_name = "Manager Account"
    db.commit()

    app_row = _make_app(db, driver)
    app_row.full_name = "Manager Account"  # stale/wrong form name (the bug we fixed)
    app_row.email = hr.email
    db.commit()

    opened = client.post(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"user_id": driver.id, "application_id": app_row.id},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["full_name"] == "Driver Account"
    assert opened.json()["application_id"] == app_row.id

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(hr)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine
    assert mine[0]["full_name"] == "Driver Account"


def test_driver_cannot_open_or_list_contacts(client: TestClient, db: Session):
    driver = _make_user(db, email="driver.open@test.com")
    hr = _make_user(db, email="hr.open@test.com", role="hr")
    _make_app(db, driver)

    opened = client.post(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"user_id": hr.id},
    )
    assert opened.status_code == 403

    contacts = client.get(
        "/api/v1/chat/contacts",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert contacts.status_code == 403


def test_driver_auto_support_thread_and_first_responder_name(
    client: TestClient, db: Session
):
    driver = _make_user(db, email="driver.support@test.com")
    driver.full_name = "I Am Driver"
    db.commit()
    hr = _make_user(db, email="hr.support@test.com", role="hr")
    hr.full_name = "First Responder"
    db.commit()
    other = _make_user(db, email="hr.other@test.com", role="hr")
    other.full_name = "Second Manager"
    db.commit()
    app_row = _make_app(db, driver)

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine, "driver always has a support thread"
    assert mine[0]["full_name"] is None

    # Driver writes first — still unassigned
    send_driver = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"body": "need help"},
    )
    assert send_driver.status_code == 200

    # First manager reply binds peer; later manager does not replace it
    send_hr = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"body": "hello, I can help"},
    )
    assert send_hr.status_code == 200
    send_other = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(other)}"},
        json={"body": "also here"},
    )
    assert send_other.status_code == 200

    threads2 = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads2.status_code == 200
    mine2 = [t for t in threads2.json() if t["application_id"] == app_row.id]
    assert mine2
    assert mine2[0]["full_name"] == "First Responder"


def test_empty_opened_thread_survives_refresh(client: TestClient, db: Session):
    driver = _make_user(db, email="driver.empty@test.com")
    hr = _make_user(db, email="hr.empty@test.com", role="hr")
    app_row = _make_app(db, driver)

    opened = client.post(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"user_id": driver.id, "application_id": app_row.id},
    )
    assert opened.status_code == 200

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(hr)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine, "empty opened chat must stay in the list after refresh"
    assert mine[0]["last_message_body"] is None


def test_delete_thread_hard_removes_messages_and_cursors(
    client: TestClient, db: Session
):
    from app.models.message import ApplicationChatRead, ApplicationMessage

    driver = _make_user(db, email="driver.del@test.com")
    hr = _make_user(db, email="hr.del@test.com", role="hr")
    app_row = _make_app(db, driver)
    headers_hr = {"Authorization": f"Bearer {_token(hr)}"}

    client.post(
        "/api/v1/chat/threads",
        headers=headers_hr,
        json={"user_id": driver.id, "application_id": app_row.id},
    )
    send = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers=headers_hr,
        json={"body": "to be wiped"},
    )
    assert send.status_code == 200
    assert db.query(ApplicationMessage).filter(
        ApplicationMessage.application_id == app_row.id
    ).count() >= 1
    assert db.query(ApplicationChatRead).filter(
        ApplicationChatRead.application_id == app_row.id
    ).count() >= 1

    deleted = client.delete(
        f"/api/v1/chat/threads/{app_row.id}",
        headers=headers_hr,
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["success"] is True
    assert deleted.json()["deleted_count"] >= 1

    db.expire_all()
    assert (
        db.query(ApplicationMessage)
        .filter(ApplicationMessage.application_id == app_row.id)
        .count()
        == 0
    ), "messages must be hard-deleted, not soft-deleted"
    assert (
        db.query(ApplicationChatRead)
        .filter(ApplicationChatRead.application_id == app_row.id)
        .count()
        == 0
    ), "read cursors must be removed so chat leaves the list"

    threads_hr = client.get("/api/v1/chat/threads", headers=headers_hr)
    assert threads_hr.status_code == 200
    assert all(t["application_id"] != app_row.id for t in threads_hr.json())

    threads_driver = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads_driver.status_code == 200
    # Support thread remains for the driver, but without messages
    driver_threads = [
        t for t in threads_driver.json() if t["application_id"] == app_row.id
    ]
    assert driver_threads
    assert driver_threads[0]["last_message_body"] is None


def test_driver_thread_title_from_last_other_sender_without_peer(
    client: TestClient, db: Session
):
    """If peer_user_id was never saved, fall back to the other party's messages."""
    from app.models.message import ApplicationChatRead

    driver = _make_user(db, email="driver.fallback@test.com")
    driver.full_name = "Driver Name"
    db.commit()
    hr = _make_user(db, email="hr.fallback@test.com", role="hr")
    hr.full_name = "Manager From Messages"
    db.commit()
    app_row = _make_app(db, driver)

    send = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"body": "hello from hr"},
    )
    assert send.status_code == 200

    # Simulate legacy open cursor without peer_user_id
    db.query(ApplicationChatRead).filter(
        ApplicationChatRead.user_id == driver.id,
        ApplicationChatRead.application_id == app_row.id,
    ).delete(synchronize_session=False)
    db.add(
        ApplicationChatRead(
            application_id=app_row.id,
            user_id=driver.id,
            last_read_message_id=0,
            peer_user_id=None,
        )
    )
    db.commit()

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine
    assert mine[0]["full_name"] == "Manager From Messages"


def test_peer_last_read_message_id_on_message_page(client: TestClient, db: Session):
    driver = _make_user(db, email="driver.ticks@test.com")
    hr = _make_user(db, email="hr.ticks@test.com", role="hr")
    app_row = _make_app(db, driver)

    send = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"body": "hello ticks"},
    )
    assert send.status_code == 200
    msg_id = send.json()["id"]

    before = client.get(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert before.status_code == 200
    assert before.json()["peer_last_read_message_id"] in (0, None)

    read = client.post(
        f"/api/v1/chat/threads/{app_row.id}/read",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"message_id": msg_id},
    )
    assert read.status_code == 200

    after = client.get(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert after.status_code == 200
    assert after.json()["peer_last_read_message_id"] >= msg_id


def test_first_manager_reply_persists_peer_user_id(client: TestClient, db: Session):
    from app.models.message import ApplicationChatRead

    driver = _make_user(db, email="driver.peerid@test.com")
    hr = _make_user(db, email="hr.peerid@test.com", role="hr")
    app_row = _make_app(db, driver)

    # Opening support list creates driver cursor without peer
    client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    send = client.post(
        f"/api/v1/chat/threads/{app_row.id}/messages",
        headers={"Authorization": f"Bearer {_token(hr)}"},
        json={"body": "assigned"},
    )
    assert send.status_code == 200

    db.expire_all()
    row = (
        db.query(ApplicationChatRead)
        .filter(
            ApplicationChatRead.user_id == driver.id,
            ApplicationChatRead.application_id == app_row.id,
        )
        .first()
    )
    assert row is not None
    assert row.peer_user_id == hr.id


def test_ws_chat_typing_payload_and_fanout_dedupe():
    from app.services import chat_service

    chat_service.reset_typing_state_for_tests()
    payload = chat_service.ws_chat_typing(
        application_id=7,
        user_id=3,
        is_typing=True,
        app_user_id=3,
    )
    assert payload["type"] == "CHAT_TYPING"
    assert payload["data"]["application_id"] == 7
    assert payload["data"]["user_id"] == 3
    assert payload["data"]["is_typing"] is True

    assert chat_service.should_fanout_typing(3, 7, True) is True
    assert chat_service.should_fanout_typing(3, 7, True) is False  # within heartbeat
    assert chat_service.should_fanout_typing(3, 7, False) is True
    assert chat_service.should_fanout_typing(3, 7, False) is False  # redundant stop
    assert chat_service.should_fanout_typing(3, 7, True) is True


def test_typing_user_rate_limit_blocks_flood():
    from app.services import chat_service

    chat_service.reset_typing_state_for_tests()
    uid = 99
    for _ in range(chat_service.TYPING_USER_RATE_PER_MINUTE):
        assert chat_service.allow_typing_request(uid) is True
    assert chat_service.allow_typing_request(uid) is False


def test_typing_handler_denies_stranger_and_allows_peer(
    client: TestClient, db: Session, monkeypatch
):
    import asyncio

    from app.main import _handle_ws_chat_typing
    from app.services import chat_service

    chat_service.reset_typing_state_for_tests()
    owner = _make_user(db, email="typing.owner@test.com")
    stranger = _make_user(db, email="typing.stranger@test.com")
    hr = _make_user(db, email="typing.hr@test.com", role="hr")
    app_row = _make_app(db, owner)

    sent: list[dict] = []

    async def _capture(message, *, app_user_id=None, extra_user_ids=None):
        sent.append(message)

    monkeypatch.setattr(
        "app.main.ws_manager.notify_application_parties",
        _capture,
    )

    payload = {
        "type": "CHAT_TYPING",
        "data": {"application_id": app_row.id, "is_typing": True},
    }
    asyncio.run(_handle_ws_chat_typing(stranger.id, payload))
    assert sent == []

    asyncio.run(_handle_ws_chat_typing(hr.id, payload))
    assert len(sent) == 1
    assert sent[0]["type"] == "CHAT_TYPING"
    assert sent[0]["data"]["user_id"] == hr.id
    assert sent[0]["data"]["is_typing"] is True


def test_ws_typing_roundtrip(client: TestClient, db: Session):
    from app.services import chat_service

    chat_service.reset_typing_state_for_tests()
    driver = _make_user(db, email="typing.ws.driver@test.com")
    hr = _make_user(db, email="typing.ws.hr@test.com", role="hr")
    app_row = _make_app(db, driver)

    with client.websocket_connect(f"/api/v1/ws?token={_token(hr)}") as hr_ws:
        with client.websocket_connect(f"/api/v1/ws?token={_token(driver)}") as driver_ws:
            driver_ws.send_json(
                {
                    "type": "CHAT_TYPING",
                    "data": {"application_id": app_row.id, "is_typing": True},
                }
            )
            event = hr_ws.receive_json()
            assert event["type"] == "CHAT_TYPING"
            assert event["data"]["application_id"] == app_row.id
            assert event["data"]["user_id"] == driver.id
            assert event["data"]["is_typing"] is True


def test_ws_typing_clears_on_disconnect(client: TestClient, db: Session):
    from app.services import chat_service

    chat_service.reset_typing_state_for_tests()
    driver = _make_user(db, email="typing.dc.driver@test.com")
    hr = _make_user(db, email="typing.dc.hr@test.com", role="hr")
    app_row = _make_app(db, driver)

    with client.websocket_connect(f"/api/v1/ws?token={_token(hr)}") as hr_ws:
        with client.websocket_connect(f"/api/v1/ws?token={_token(driver)}") as driver_ws:
            driver_ws.send_json(
                {
                    "type": "CHAT_TYPING",
                    "data": {"application_id": app_row.id, "is_typing": True},
                }
            )
            assert hr_ws.receive_json()["data"]["is_typing"] is True
        stop = hr_ws.receive_json()
        assert stop["type"] == "CHAT_TYPING"
        assert stop["data"]["user_id"] == driver.id
        assert stop["data"]["is_typing"] is False
