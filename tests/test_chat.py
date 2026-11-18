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


def test_driver_open_thread_shows_manager_name_not_own(
    client: TestClient, db: Session
):
    driver = _make_user(db, email="driver.open@test.com")
    driver.full_name = "I Am Driver"
    db.commit()
    hr = _make_user(db, email="hr.open@test.com", role="hr")
    hr.full_name = "I Am Manager"
    db.commit()
    app_row = _make_app(db, driver)

    opened = client.post(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"user_id": hr.id, "application_id": app_row.id},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["full_name"] == "I Am Manager"
    assert opened.json()["full_name"] != driver.full_name

    threads = client.get(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
    )
    assert threads.status_code == 200
    mine = [t for t in threads.json() if t["application_id"] == app_row.id]
    assert mine
    assert mine[0]["full_name"] == "I Am Manager"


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
    assert all(t["application_id"] != app_row.id for t in threads_driver.json())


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


def test_open_thread_persists_peer_user_id(client: TestClient, db: Session):
    from app.models.message import ApplicationChatRead

    driver = _make_user(db, email="driver.peerid@test.com")
    hr = _make_user(db, email="hr.peerid@test.com", role="hr")
    app_row = _make_app(db, driver)

    res = client.post(
        "/api/v1/chat/threads",
        headers={"Authorization": f"Bearer {_token(driver)}"},
        json={"user_id": hr.id},
    )
    assert res.status_code == 200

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
