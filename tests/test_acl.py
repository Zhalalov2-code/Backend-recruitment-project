"""
Простые проверки ACL: без токена — 401, user не видит чужие анкеты.
Запуск: .venv/bin/pytest tests/test_acl.py -q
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
    app_row = Application(
        user_id=owner.id,
        full_name=owner.full_name,
        email=owner.email,
        phone="+37060000000",
        status="NEW",
        signature_data="x" * 60,
    )
    db.add(app_row)
    db.commit()
    db.refresh(app_row)
    return app_row


def test_list_applications_requires_auth(client: TestClient):
    response = client.get("/api/v1/applications")
    assert response.status_code == 401


def test_list_applications_user_forbidden(client: TestClient, db: Session):
    user = _make_user(db, email="driver@test.com", role="user")
    response = client.get(
        "/api/v1/applications",
        headers={"Authorization": f"Bearer {_token(user)}"},
    )
    assert response.status_code == 403


def test_list_applications_hr_ok(client: TestClient, db: Session):
    hr = _make_user(db, email="hr@test.com", role="hr")
    response = client.get(
        "/api/v1/applications",
        headers={"Authorization": f"Bearer {_token(hr)}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total"] == 0


def test_user_cannot_read_foreign_application(client: TestClient, db: Session):
    owner = _make_user(db, email="owner@test.com")
    other = _make_user(db, email="other@test.com")
    app_row = _make_app(db, owner)

    response = client.get(
        f"/api/v1/applications/{app_row.id}",
        headers={"Authorization": f"Bearer {_token(other)}"},
    )
    assert response.status_code == 403


def test_owner_can_read_own_application(client: TestClient, db: Session):
    owner = _make_user(db, email="owner2@test.com")
    app_row = _make_app(db, owner)

    response = client.get(
        f"/api/v1/applications/{app_row.id}",
        headers={"Authorization": f"Bearer {_token(owner)}"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == app_row.id


def test_status_update_requires_staff(client: TestClient, db: Session):
    owner = _make_user(db, email="owner3@test.com")
    app_row = _make_app(db, owner)

    response = client.patch(
        f"/api/v1/applications/{app_row.id}/status",
        json={"new_status": "APPROVED"},
        headers={"Authorization": f"Bearer {_token(owner)}"},
    )
    assert response.status_code == 403
