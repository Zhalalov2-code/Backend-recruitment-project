"""
Сохранение base64-файлов анкеты на диск.
Только разрешённые MIME и размер до MAX_MEDIA_BYTES.
"""
import base64
import logging
import os
import re
import uuid
from typing import Dict, Optional, Tuple

from ..core.config import settings

logger = logging.getLogger("portus.storage")

MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}


def get_app_uploads_dir(app_id: int) -> str:
    path = os.path.join(settings.UPLOADS_DIR, "applications", f"app_{app_id}")
    os.makedirs(path, exist_ok=True)
    return path


def save_base64_file(data_url: str, app_id: int, file_key: str) -> Optional[str]:
    if not data_url or not isinstance(data_url, str):
        return None

    data_clean = data_url.strip()
    if not data_clean:
        return None

    # Уже сохранённый путь или внешний URL — не трогаем
    if (
        data_clean.startswith("http://")
        or data_clean.startswith("https://")
        or data_clean.startswith("/uploads/")
    ):
        return data_clean

    if not data_clean.startswith("data:"):
        return data_clean

    try:
        header, b64_content = data_clean.split(",", 1)
        mime_match = re.search(r"data:([^;]+);base64", header)
        mime_type = (mime_match.group(1) if mime_match else "image/jpeg").lower()

        if mime_type not in MEDIA_EXTENSIONS:
            logger.warning("Rejected mime type %s for app #%s", mime_type, app_id)
            return None

        file_bytes = base64.b64decode(b64_content, validate=True)
        if len(file_bytes) > settings.MAX_MEDIA_BYTES:
            logger.warning(
                "Rejected oversized file %s for app #%s (%s bytes)",
                file_key,
                app_id,
                len(file_bytes),
            )
            return None

        ext = MEDIA_EXTENSIONS[mime_type]
        if file_key == "signature":
            ext = ".png"

        target_dir = get_app_uploads_dir(app_id)
        filename = f"{file_key}{ext}"
        file_path = os.path.join(target_dir, filename)

        for possible_ext in [".jpg", ".jpeg", ".png", ".webp", ".pdf"]:
            old_file = os.path.join(target_dir, f"{file_key}{possible_ext}")
            if os.path.exists(old_file) and old_file != file_path:
                try:
                    os.remove(old_file)
                except OSError:
                    pass

        with open(file_path, "wb") as f:
            f.write(file_bytes)

        relative_url = f"/uploads/applications/app_{app_id}/{filename}"
        try:
            from .object_storage import s3_enabled, upload_bytes

            if s3_enabled():
                key = f"applications/app_{app_id}/{filename}"
                upload_bytes(key, file_bytes, mime_type)
        except Exception as exc:
            logger.warning("S3 mirror skipped for %s: %s", relative_url, exc)
        logger.info("Saved %s (%s bytes)", relative_url, len(file_bytes))
        return relative_url
    except Exception as exc:
        logger.error("Error saving %s for app #%s: %s", file_key, app_id, exc)
        return None


def save_residence_permit_pdf(app_id: int, data_url: str) -> Optional[str]:
    """Save issued residence-permit PDF. Rejects non-PDF payloads."""
    if not data_url or not isinstance(data_url, str):
        return None
    cleaned = data_url.strip()
    if cleaned.startswith("data:") and "application/pdf" not in cleaned.lower():
        logger.warning("Rejected non-PDF residence permit for app #%s", app_id)
        return None
    return save_base64_file(cleaned, app_id, "residence_permit")


def save_chat_upload(
    app_id: int, file_bytes: bytes, mime_type: str
) -> Optional[Tuple[str, str, int]]:
    """Save raw upload bytes. Returns (url, mime, size) or None."""
    mime = (mime_type or "").lower().split(";")[0].strip()
    if mime not in MEDIA_EXTENSIONS:
        logger.warning("Rejected chat mime %s for app #%s", mime, app_id)
        return None
    if not file_bytes or len(file_bytes) > settings.MAX_MEDIA_BYTES:
        logger.warning(
            "Rejected chat file size for app #%s (%s bytes)",
            app_id,
            len(file_bytes) if file_bytes else 0,
        )
        return None
    try:
        ext = MEDIA_EXTENSIONS[mime]
        filename = f"chat_{uuid.uuid4().hex}{ext}"
        target_dir = get_app_uploads_dir(app_id)
        file_path = os.path.join(target_dir, filename)
        with open(file_path, "wb") as f:
            f.write(file_bytes)
        relative_url = f"/uploads/applications/app_{app_id}/{filename}"
        try:
            from .object_storage import s3_enabled, upload_bytes

            if s3_enabled():
                upload_bytes(f"applications/app_{app_id}/{filename}", file_bytes, mime)
        except Exception as exc:
            logger.warning("S3 mirror skipped for chat upload: %s", exc)
        return relative_url, mime, len(file_bytes)
    except Exception as exc:
        logger.error("Error saving chat upload for app #%s: %s", app_id, exc)
        return None


def save_bytes_as_key(
    app_id: int, file_bytes: bytes, file_key: str, mime_type: str
) -> Optional[str]:
    """Save bytes under a stable key (e.g. residence_permit.pdf)."""
    mime = (mime_type or "").lower().split(";")[0].strip()
    if mime not in MEDIA_EXTENSIONS:
        return None
    if not file_bytes or len(file_bytes) > settings.MAX_MEDIA_BYTES:
        return None
    try:
        ext = MEDIA_EXTENSIONS[mime]
        target_dir = get_app_uploads_dir(app_id)
        filename = f"{file_key}{ext}"
        file_path = os.path.join(target_dir, filename)
        for possible_ext in [".jpg", ".jpeg", ".png", ".webp", ".pdf"]:
            old_file = os.path.join(target_dir, f"{file_key}{possible_ext}")
            if os.path.exists(old_file) and old_file != file_path:
                try:
                    os.remove(old_file)
                except OSError:
                    pass
        with open(file_path, "wb") as f:
            f.write(file_bytes)
        relative_url = f"/uploads/applications/app_{app_id}/{filename}"
        try:
            from .object_storage import s3_enabled, upload_bytes

            if s3_enabled():
                upload_bytes(f"applications/app_{app_id}/{filename}", file_bytes, mime)
        except Exception as exc:
            logger.warning("S3 mirror skipped for %s: %s", file_key, exc)
        return relative_url
    except Exception as exc:
        logger.error("Error saving %s for app #%s: %s", file_key, app_id, exc)
        return None


def save_chat_attachment(
    app_id: int, data_url: str
) -> Optional[Tuple[str, str]]:
    """
    Save a chat attachment with a unique filename.
    Returns (relative_url, mime_type) or None.
    """
    if not data_url or not isinstance(data_url, str):
        return None

    data_clean = data_url.strip()
    if not data_clean.startswith("data:"):
        return None

    try:
        header, b64_content = data_clean.split(",", 1)
        mime_match = re.search(r"data:([^;]+);base64", header)
        mime_type = (mime_match.group(1) if mime_match else "").lower()
        file_bytes = base64.b64decode(b64_content, validate=True)
        saved = save_chat_upload(app_id, file_bytes, mime_type)
        if not saved:
            return None
        return saved[0], saved[1]
    except Exception as exc:
        logger.error("Error saving chat attachment for app #%s: %s", app_id, exc)
        return None


def save_application_media(
    app_id: int, media_dict: Dict[str, Optional[str]]
) -> Dict[str, Optional[str]]:
    mapping = {
        "signature_data": "signature",
        "passport_photo": "passport",
        "license_front_photo": "license_front",
        "license_back_photo": "license_back",
        "police_clearance_photo": "police_clearance",
        "visa_or_residence_photo": "visa_or_residence",
        "visa_or_residence_back_photo": "visa_or_residence_back",
        "residence_permit_pdf": "residence_permit",
    }

    urls: Dict[str, Optional[str]] = {}
    for field_name, file_key in mapping.items():
        if field_name not in media_dict or media_dict[field_name] is None:
            continue
        raw = media_dict[field_name]
        if raw and raw.strip():
            urls[field_name] = save_base64_file(raw, app_id, file_key)
        else:
            urls[field_name] = None
    return urls


def delete_application_files(app_id: int) -> None:
    target_dir = os.path.join(settings.UPLOADS_DIR, "applications", f"app_{app_id}")
    if not os.path.exists(target_dir):
        return
    try:
        for fname in os.listdir(target_dir):
            fpath = os.path.join(target_dir, fname)
            if os.path.isfile(fpath):
                os.remove(fpath)
        os.rmdir(target_dir)
    except OSError as exc:
        logger.warning("Failed to remove uploads for app #%s: %s", app_id, exc)
