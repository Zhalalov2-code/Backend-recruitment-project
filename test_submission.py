from fastapi.testclient import TestClient
from app.main import app
from app.api.v1.endpoints import auth as auth_endpoint

client = TestClient(app)


def fake_verify_firebase_id_token(id_token):
    return {
        "uid": "test-firebase-uid",
        "email": "test-user@example.com",
        "email_verified": id_token == "verified-token",
        "name": "Иванов Иван",
    }


auth_endpoint.verify_firebase_id_token = fake_verify_firebase_id_token
auth_endpoint.delete_firebase_user = lambda uid: None


def test_api():
    # 1. Health check
    res = client.get("/api/v1/health")
    if res.status_code == 404:
        res = client.get("/health")
    assert res.status_code == 200
    print("Health check OK:", res.json())

    # 2. Countries list
    res = client.get("/api/v1/countries")
    assert res.status_code == 200
    print(f"Countries loaded: {len(res.json())}")

    test_email = "test-user@example.com"
    res = client.post("/api/v1/auth/firebase", json={"id_token": "unverified-token"})
    assert res.status_code == 403
    print("Unverified Firebase email correctly rejected")

    res = client.post("/api/v1/auth/register", json={})
    assert res.status_code == 410
    res = client.post("/api/v1/auth/login", json={})
    assert res.status_code == 410

    # 3. Exchange a verified Firebase ID token for the application JWT
    res = client.post("/api/v1/auth/firebase", json={
        "id_token": "verified-token",
        "full_name": "Иванов Иван",
        "phone": "+37060000000",
    })
    assert res.status_code == 200
    token = res.json()["access_token"]
    auth_headers = {"Authorization": f"Bearer {token}"}
    print("Firebase token exchange OK:", res.json())

    from app.core.security import create_access_token
    legacy_token = create_access_token({"sub": str(res.json()["user_id"])})
    legacy_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {legacy_token}"},
    )
    assert legacy_response.status_code == 401

    # 5. Create application with auth
    app_payload = {
        "fee_tier": "standard_160",
        "full_name": "Иванов Иван",
        "phone": "+37060000000",
        "email": test_email,
        "birth_date": "1990-05-15",
        "birth_country": "Кыргызстан",
        "birth_city": "Бишкек",
        "birth_citizenship": "Кыргызстан",
        "marital_status": "single",
        "departure_address": "ул. Чуй 123",
        "declaration_purpose": "first_time",
        "declaration_date": "2026-10-22",
        "signature_data": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAGQAAAAyCAYAAACqJvy+AAAABmJLR0QA/wD/AP+gvaeTAAAACXBIWXMAAAsTAAALEwEAmpwYAAAAB3RJTUUH4wMDFTYi3lY0NwAAAB1pVFh0Q29tbWVudAAAAAAAQ3JlYXRlZCB3aXRoIEdJTVBkSubgAAACgUlEQVR42u3dsW4TQRSF4f+79s5m",
        "visited_countries": {"BY": "2023.01.01-2023.02.01"}
    }
    res = client.post("/api/v1/applications", json=app_payload, headers=auth_headers)
    assert res.status_code == 201
    app_id = res.json()["application_id"]
    print(f"Application #{app_id} created successfully")

    # 6. PUT application (update application data)
    res = client.put(f"/api/v1/applications/{app_id}", json={
        "full_name": "Иванов Иван Иванович (Обновлено)",
        "birth_city": "Ош",
        "fee_tier": "urgent_320"
    }, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["success"] is True
    print(f"Application #{app_id} updated successfully (PUT)")

    # 7. Verify updated application
    res = client.get(f"/api/v1/applications/{app_id}")
    assert res.status_code == 200
    assert res.json()["full_name"] == "Иванов Иван Иванович (Обновлено)"
    assert res.json()["birth_city"] == "Ош"
    assert res.json()["fee_tier"] == "urgent_320"
    print(f"Verified Application #{app_id} data matches PUT update")

    # 8. PUT user profile (update personal data)
    res = client.put("/api/v1/auth/profile", json={
        "full_name": "Иванов Иван Иванович (Профиль)",
        "phone": "+37069999999"
    }, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["success"] is True
    assert res.json()["user"]["full_name"] == "Иванов Иван Иванович (Профиль)"
    updated_token = res.json()["access_token"]
    profile_res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {updated_token}"},
    )
    assert profile_res.status_code == 200
    print("User profile updated successfully (PUT)")

    # 9. Cancel application (soft delete -> CANCELLED status)
    res = client.delete(f"/api/v1/applications/{app_id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["status"] == "CANCELLED"
    assert res.json()["cancelled_at"] is not None
    print(f"Application #{app_id} soft cancelled: status CANCELLED, will be purged in 7 days")

    # 10. Verify application is in CANCELLED status
    res = client.get(f"/api/v1/applications/{app_id}")
    assert res.status_code == 200
    assert res.json()["status"] == "CANCELLED"
    print(f"Verified Application #{app_id} status is 'CANCELLED'")

    # 11. Restore application
    res = client.post(f"/api/v1/applications/{app_id}/restore", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["status"] in ["NEW", "IN_REVIEW"]
    print(f"Application #{app_id} restored back to active status")

    # 12. Cancel again and simulate 8 days expiration for automatic purge
    res = client.delete(f"/api/v1/applications/{app_id}", headers=auth_headers)
    assert res.status_code == 200
    from app.core.database import SessionLocal
    from app.models.application import Application
    from app.api.v1.endpoints.applications import purge_expired_cancelled_applications
    from datetime import datetime, timedelta, timezone
    
    with SessionLocal() as db:
        app_obj = db.query(Application).filter(Application.id == app_id).first()
        app_obj.cancelled_at = datetime.now(timezone.utc) - timedelta(days=8)
        db.commit()
        purged = purge_expired_cancelled_applications(db, days=7)
        assert purged >= 1
    print(f"Purge job executed: expired application #{app_id} purged automatically")

    # 13. Verify expired application is permanently deleted
    res = client.get(f"/api/v1/applications/{app_id}")
    assert res.status_code == 404
    print(f"Verified expired Application #{app_id} returns 404 after auto-purge")

    # 14. DELETE user profile (personal data GDPR removal)
    res = client.delete("/api/v1/auth/profile", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["success"] is True
    print("User account and personal data deleted successfully (DELETE)")

    # 15. Verify the legacy password login stays disabled
    res = client.post("/api/v1/auth/login", json={
        "login": test_email,
        "password": "secretpassword"
    })
    assert res.status_code == 410
    print("Verified legacy password login remains disabled")

    print("\nВСЕ ТЕСТЫ НОВОГО БЭКЕНДА (POST, GET, PUT, CANCEL, RESTORE, AUTO-PURGE, DELETE) ПРОЙДЕНЫ УСПЕШНО!")

if __name__ == "__main__":
    test_api()
