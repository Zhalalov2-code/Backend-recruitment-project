"""
Optional Redis helpers. When REDIS_URL is unset, callers use in-process fallbacks.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from .config import settings

logger = logging.getLogger("portus.redis")

_redis: Any = None
_tried = False


def get_redis():
    """Return a sync Redis client or None."""
    global _redis, _tried
    if _tried:
        return _redis
    _tried = True
    url = (settings.REDIS_URL or "").strip()
    if not url:
        return None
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


def redis_rate_limit(key: str, limit: int, window_seconds: int = 60) -> bool:
    """
    Return True if allowed, False if rate-limited.
    No Redis → caller should use local fallback.
    """
    client = get_redis()
    if client is None:
        return True  # signal "use local"
    try:
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        count, _ = pipe.execute()
        return int(count) <= limit
    except Exception as exc:
        logger.warning("Redis rate-limit failed: %s", exc)
        return True
