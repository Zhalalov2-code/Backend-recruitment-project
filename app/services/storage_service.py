import os
import re
import base64
import logging
from typing import Optional, Dict, Any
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
    """Возвращает абсолютный путь к папке файлов конкретной анкеты."""
    path = os.path.join(settings.UPLOADS_DIR, "applications", f"app_{app_id}")
    os.makedirs(path, exist_ok=True)
    return path

def save_base64_file(data_url: str, app_id: int, file_key: str) -> Optional[str]:
    """
    Декодирует Base64 DataURL и сохраняет в локальную папку:
    uploads/applications/app_{id}/{file_key}.{ext}
    
    Возвращает относительный URL для базы данных, например:
    /uploads/applications/app_{id}/{file_key}.jpg
    
    Если data_url уже является ссылкой (начинается с http/https или /uploads),
    возвращает её без изменений (готово для будущей миграции на S3).
    """
    if not data_url or not isinstance(data_url, str):
        return None

    data_clean = data_url.strip()
    if not data_clean:
        return None

    # Если уже ссылка (S3 или ранее сохраненный файл) — не трогаем
    if data_clean.startswith("http://") or data_clean.startswith("https://") or data_clean.startswith("/uploads/"):
        return data_clean

    # Если это не Base64 Data URL — возвращаем как есть
    if not data_clean.startswith("data:"):
        return data_clean

    try:
        # Парсим mime type и данные
        # Формат: data:image/jpeg;base64,.....
        header, b64_content = data_clean.split(",", 1)
        mime_match = re.search(r"data:([^;]+);base64", header)
        mime_type = mime_match.group(1).lower() if mime_match else "image/jpeg"

        ext = MEDIA_EXTENSIONS.get(mime_type, ".jpg")
        if "pdf" in mime_type:
            ext = ".pdf"
        elif "png" in mime_type or file_key == "signature":
            ext = ".png"

        target_dir = get_app_uploads_dir(app_id)
        filename = f"{file_key}{ext}"
        file_path = os.path.join(target_dir, filename)

        # Удаляем старые файлы с этим ключом и другими расширениями, если были
        for possible_ext in [".jpg", ".jpeg", ".png", ".webp", ".pdf"]:
            old_file = os.path.join(target_dir, f"{file_key}{possible_ext}")
            if os.path.exists(old_file) and old_file != file_path:
                try:
                    os.remove(old_file)
                except OSError:
                    pass

        # Декодируем и записываем файл
        file_bytes = base64.b64decode(b64_content)
        with open(file_path, "wb") as f:
            f.write(file_bytes)

        # Относительный публичный URL для базы данных и отдачи через FastAPI / Nginx
        relative_url = f"/uploads/applications/app_{app_id}/{filename}"
        logger.info(f"Saved media file for app #{app_id}: {relative_url} ({len(file_bytes)} bytes)")
        return relative_url
    except Exception as e:
        logger.error(f"Error saving base64 file {file_key} for app #{app_id}: {e}")
        # В случае ошибки возвращаем исходные данные, чтобы не потерять инфо
        return data_clean

def save_application_media(app_id: int, media_dict: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
    """
    Сохраняет все переданные медиафайлы анкеты на диск и возвращает
    словарь с относительными URL-ссылками.
    """
    urls_dict: Dict[str, Optional[str]] = {}
    
    file_key_mapping = {
        "signature_data": "signature",
        "passport_photo": "passport",
        "license_front_photo": "license_front",
        "license_back_photo": "license_back",
        "police_clearance_photo": "police_clearance",
        "visa_or_residence_photo": "visa_or_residence",
        "visa_or_residence_back_photo": "visa_or_residence_back",
    }

    for field_name, file_key in file_key_mapping.items():
        if field_name in media_dict and media_dict[field_name] is not None:
            raw_value = media_dict[field_name]
            if raw_value and raw_value.strip():
                urls_dict[field_name] = save_base64_file(raw_value, app_id, file_key)
            else:
                urls_dict[field_name] = None

    return urls_dict

def delete_application_files(app_id: int) -> None:
    """Удаляет всю папку с документами анкеты при безвозвратном удалении."""
    target_dir = os.path.join(settings.UPLOADS_DIR, "applications", f"app_{app_id}")
    if os.path.exists(target_dir):
        try:
            for fname in os.listdir(target_dir):
                fpath = os.path.join(target_dir, fname)
                if os.path.isfile(fpath):
                    os.remove(fpath)
            os.rmdir(target_dir)
            logger.info(f"Purged uploads directory for app #{app_id}")
        except OSError as e:
            logger.warning(f"Failed to completely remove uploads dir for app #{app_id}: {e}")
