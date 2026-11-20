"""Human-friendly case numbers for applications (like a file / case reference)."""
from __future__ import annotations

import secrets

from sqlalchemy.orm import Session

from ..models.application import Application

# Unambiguous alphabet (no 0/O, 1/I/L) — easy to dictate over the phone.
_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_PREFIX = "PRT-"
_CODE_LEN = 6
_MAX_ATTEMPTS = 12


def _random_code() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LEN))


def format_legacy_tracking(app_id: int) -> str:
    """Deterministic code for backfilling rows created before tracking existed."""
    return f"{_PREFIX}{app_id:06d}"


def generate_tracking_number(db: Session) -> str:
    """Allocate a unique PRT-XXXXXX code. Retries on the rare collision."""
    for _ in range(_MAX_ATTEMPTS):
        candidate = f"{_PREFIX}{_random_code()}"
        exists = (
            db.query(Application.id)
            .filter(Application.tracking_number == candidate)
            .first()
        )
        if not exists:
            return candidate
    # Extremely unlikely; fall back to a longer random suffix.
    return f"{_PREFIX}{_random_code()}{_random_code()[:2]}"


def normalize_tracking_query(raw: str) -> str:
    """Normalize user/manager search input (spaces, case, optional PRT-)."""
    value = (raw or "").strip().upper().replace(" ", "")
    if value and not value.startswith(_PREFIX) and len(value) == _CODE_LEN:
        value = f"{_PREFIX}{value}"
    return value
