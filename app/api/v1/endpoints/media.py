"""
Защищённая выдача файлов анкет.
Путь: /uploads/applications/app_12/passport.jpg
"""
import os

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from ....core.config import settings
from ....core.database import get_db
from ....core.deps import optional_bearer, require_app_access
from ....core.security import decode_access_token
from ....models.application import Application
from ....models.user import User
from ....services.object_storage import key_from_upload_path, s3_enabled, signed_url

router = APIRouter()


def _load_user(db: Session, token: str) -> User:
    subject = decode_access_token(token)
    if not subject:
        raise HTTPException(status_code=401, detail="Invalid token")
    try:
        user_id = int(subject["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token")
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def _app_id_from_path(relative_path: str) -> int:
    parts = relative_path.strip("/").split("/")
    # uploads / applications / app_12 / file.jpg
    if len(parts) < 4 or parts[0] != "uploads" or parts[1] != "applications":
        raise HTTPException(status_code=400, detail="Invalid file path")
    folder = parts[2]
    if not folder.startswith("app_"):
        raise HTTPException(status_code=400, detail="Invalid file path")
    try:
        return int(folder.removeprefix("app_"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file path")


@router.get("/media")
def get_protected_media(
    path: str = Query(..., description="Относительный путь /uploads/..."),
    token: str | None = Query(None, description="JWT для img/href"),
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    db: Session = Depends(get_db),
):
    if credentials is not None:
        user = _load_user(db, credentials.credentials)
    elif token:
        user = _load_user(db, token)
    else:
        raise HTTPException(status_code=401, detail="Authentication required")

    relative = path if path.startswith("/") else f"/{path}"
    if ".." in relative:
        raise HTTPException(status_code=400, detail="Invalid file path")

    app_id = _app_id_from_path(relative)
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    require_app_access(user, app)

    # /uploads/applications/... → uploads_dir/applications/...
    if not relative.startswith("/uploads/"):
        raise HTTPException(status_code=400, detail="Invalid file path")

    # Prefer short-lived signed URL when object storage is configured
    if s3_enabled():
        key = key_from_upload_path(relative)
        if key:
            url = signed_url(key)
            if url:
                return RedirectResponse(url=url, status_code=307)

    suffix = relative[len("/uploads/") :]
    abs_path = os.path.normpath(os.path.join(settings.UPLOADS_DIR, suffix))
    uploads_root = os.path.normpath(settings.UPLOADS_DIR)
    if not (
        abs_path == uploads_root
        or abs_path.startswith(uploads_root + os.sep)
    ) or not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(abs_path)
