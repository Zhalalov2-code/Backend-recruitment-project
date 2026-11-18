"""
Optional Redis helpers. When REDIS_URL is unset, callers use in-process fallbacks.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from .config import settings

logger = logging.getLogger("portus.redis")

_redis: Any = None
_last_attempt_mono: float = 0.0
_RETRY_SECONDS = 8.0


def get_redis():
    """
    Return a sync Redis client or None.

    Failed connects are retried after `_RETRY_SECONDS` so a late Redis start
    recovers without requiring a process restart.
    """
    global _redis, _last_attempt_mono

    if _redis is not None:
        return _redis

    url = (settings.REDIS_URL or "").strip()
    if not url:
        return None

    now = time.monotonic()
    if _last_attempt_mono and (now - _last_attempt_mono) < _RETRY_SECONDS:
        return None

    _last_attempt_mono = now
    try:
        import redis

        client = redis.Redis.from_url(url, decode_responses=True)
        client.ping()
        _redis = client
        logger.info("Redis connected")
    except Exception as exc:
        logger.warning("Redis unavailable (%s); using in-process fallbacks", exc)
        _redis = None
    return _redis


def reset_redis_client_for_tests() -> None:
    global _redis, _last_attempt_mono
    _redis = None
    _last_attempt_mono = 0.0
