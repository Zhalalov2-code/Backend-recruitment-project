"""
Optional S3-compatible object storage. When unset, callers keep using local disk.
"""
from __future__ import annotations

import logging
from typing import Optional

from ..core.config import settings

logger = logging.getLogger("portus.s3")
_client = None
_tried = False


def s3_enabled() -> bool:
    return bool(
        settings.S3_BUCKET
        and settings.S3_ACCESS_KEY
        and settings.S3_SECRET_KEY
    )


def get_s3_client():
    global _client, _tried
    if _tried:
        return _client
    _tried = True
    if not s3_enabled():
        return None
    try:
        import boto3

        kwargs = {
            "aws_access_key_id": settings.S3_ACCESS_KEY,
            "aws_secret_access_key": settings.S3_SECRET_KEY,
            "region_name": settings.S3_REGION,
        }
        if settings.S3_ENDPOINT_URL:
            kwargs["endpoint_url"] = settings.S3_ENDPOINT_URL
        _client = boto3.client("s3", **kwargs)
        logger.info("S3 client ready bucket=%s", settings.S3_BUCKET)
    except Exception as exc:
        logger.warning("S3 unavailable: %s", exc)
        _client = None
    return _client


def upload_bytes(key: str, data: bytes, content_type: str) -> Optional[str]:
    """Upload and return object key, or None on failure / disabled."""
    client = get_s3_client()
    if client is None:
        return None
    try:
        client.put_object(
            Bucket=settings.S3_BUCKET,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key
    except Exception as exc:
        logger.error("S3 upload failed key=%s: %s", key, exc)
        return None


def signed_url(key: str, expires_in: int = 300) -> Optional[str]:
    client = get_s3_client()
    if client is None:
        return None
    if settings.S3_PUBLIC_BASE_URL:
        return f"{settings.S3_PUBLIC_BASE_URL.rstrip('/')}/{key.lstrip('/')}"
    try:
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.S3_BUCKET, "Key": key},
            ExpiresIn=expires_in,
        )
    except Exception as exc:
        logger.error("S3 signed URL failed key=%s: %s", key, exc)
        return None


def key_from_upload_path(relative_url: str) -> Optional[str]:
    """Map /uploads/applications/app_1/x.jpg → applications/app_1/x.jpg"""
    if not relative_url:
        return None
    path = relative_url if relative_url.startswith("/") else f"/{relative_url}"
    if path.startswith("/uploads/"):
        return path[len("/uploads/") :]
    if path.startswith("s3://"):
        return path.split("s3://", 1)[-1]
    return None
