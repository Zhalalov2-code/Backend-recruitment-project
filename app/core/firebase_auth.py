import json
from functools import lru_cache
from typing import Any

import firebase_admin
from firebase_admin import auth, credentials
from firebase_admin.exceptions import FirebaseError
from google.auth.exceptions import DefaultCredentialsError

from .config import settings


class FirebaseConfigurationError(RuntimeError):
    pass


class FirebaseAuthUnavailable(RuntimeError):
    pass


class InvalidFirebaseToken(ValueError):
    pass


@lru_cache(maxsize=1)
def _get_firebase_app() -> firebase_admin.App:
    try:
        app = firebase_admin.get_app()
    except ValueError:
        app = None

    service_account_json = settings.FIREBASE_SERVICE_ACCOUNT_JSON
    project_id = settings.FIREBASE_PROJECT_ID

    if service_account_json:
        try:
            service_account = json.loads(service_account_json)
        except json.JSONDecodeError as exc:
            raise FirebaseConfigurationError(
                "FIREBASE_SERVICE_ACCOUNT_JSON must contain valid JSON"
            ) from exc
        if not isinstance(service_account, dict) or not service_account.get("project_id"):
            raise FirebaseConfigurationError(
                "Firebase service account JSON must include project_id"
            )
        service_project_id = service_account["project_id"]
        if project_id and project_id != service_project_id:
            raise FirebaseConfigurationError(
                "FIREBASE_PROJECT_ID does not match the service account project_id"
            )
        project_id = service_project_id
        try:
            credential = credentials.Certificate(service_account)
        except (ValueError, KeyError) as exc:
            raise FirebaseConfigurationError(
                "FIREBASE_SERVICE_ACCOUNT_JSON is not a valid service account"
            ) from exc
    else:
        try:
            credential = credentials.ApplicationDefault()
        except DefaultCredentialsError as exc:
            raise FirebaseConfigurationError(
                "Firebase credentials are not configured"
            ) from exc

    if not project_id:
        raise FirebaseConfigurationError(
            "Set FIREBASE_PROJECT_ID or provide a Firebase service account JSON"
        )

    if app is not None:
        if app.project_id and app.project_id != project_id:
            raise FirebaseConfigurationError(
                "The initialized Firebase app uses a different project ID"
            )
        return app

    try:
        return firebase_admin.initialize_app(
            credential,
            options={"projectId": project_id},
        )
    except ValueError as exc:
        try:
            app = firebase_admin.get_app()
        except ValueError:
            raise FirebaseConfigurationError(
                "Firebase Admin SDK could not be initialized"
            ) from exc
        if app.project_id and app.project_id != project_id:
            raise FirebaseConfigurationError(
                "The initialized Firebase app uses a different project ID"
            ) from exc
        return app
    except (FirebaseError, DefaultCredentialsError) as exc:
        raise FirebaseConfigurationError("Firebase Admin SDK could not be initialized") from exc


def verify_firebase_id_token(id_token: str) -> dict[str, Any]:
    try:
        app = _get_firebase_app()
    except FirebaseConfigurationError:
        raise

    try:
        return auth.verify_id_token(id_token, app=app, check_revoked=True)
    except (
        auth.InvalidIdTokenError,
        auth.UserDisabledError,
        auth.UserNotFoundError,
        ValueError,
    ) as exc:
        raise InvalidFirebaseToken from exc
    except FirebaseError as exc:
        raise FirebaseAuthUnavailable("Firebase token verification is unavailable") from exc


def delete_firebase_user(uid: str) -> None:
    try:
        app = _get_firebase_app()
        auth.delete_user(uid, app=app)
    except auth.UserNotFoundError:
        return
    except FirebaseConfigurationError:
        raise
    except FirebaseError as exc:
        raise FirebaseAuthUnavailable("Firebase account deletion is unavailable") from exc
