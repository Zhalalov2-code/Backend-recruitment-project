"""
WebSocket: только авторизованные клиенты.
С событиями через optional Redis pub/sub для multi-worker доставки.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Iterable, Optional

from fastapi import WebSocket

from .config import settings

logger = logging.getLogger("portus.websocket")

WS_CHANNEL = "portus:ws"


PRESENCE_TTL_SECONDS = 120


class ConnectionManager:
    def __init__(self):
        # socket -> краткие данные пользователя
        self.active: dict[WebSocket, dict[str, Any]] = {}
        self._redis_task: Optional[asyncio.Task] = None
        self._async_redis: Any = None

    def _presence_key(self, user_id: int) -> str:
        return f"portus:ws:online:{user_id}"

    async def _ensure_async_redis(self):
        """Reuse one async Redis client/pool for publish + pubsub listener."""
        if self._async_redis is not None:
            return self._async_redis
        url = (settings.REDIS_URL or "").strip()
        if not url:
            return None
        try:
            import redis.asyncio as aioredis
        except ImportError:
            logger.warning("redis package missing; WS cross-worker fanout disabled")
            return None
        try:
            self._async_redis = aioredis.from_url(url, decode_responses=True)
            await self._async_redis.ping()
            logger.info("WS async Redis client ready")
            return self._async_redis
        except Exception as exc:
            logger.warning("WS async Redis connect failed: %s", exc)
            self._async_redis = None
            return None

    async def close(self) -> None:
        """Cancel listener and close the shared async Redis client (app lifespan)."""
        if self._redis_task and not self._redis_task.done():
            self._redis_task.cancel()
            try:
                await self._redis_task
            except (asyncio.CancelledError, Exception):
                pass
        self._redis_task = None
        if self._async_redis is not None:
            try:
                await self._async_redis.aclose()
            except Exception as exc:
                logger.warning("WS async Redis close failed: %s", exc)
            self._async_redis = None

    def _mark_presence(self, user_id: int, *, delta: int) -> None:
        """Track online users across workers via Redis connection counter + TTL."""
        from .redis_client import get_redis

        redis = get_redis()
        if redis is None:
            return
        key = self._presence_key(user_id)
        try:
            if delta > 0:
                redis.incr(key)
                redis.expire(key, PRESENCE_TTL_SECONDS)
            else:
                n = int(redis.decr(key) or 0)
                if n <= 0:
                    redis.delete(key)
                else:
                    redis.expire(key, PRESENCE_TTL_SECONDS)
        except Exception as exc:
            logger.warning("Presence update failed user=%s: %s", user_id, exc)

    def refresh_presence(self, user_id: int) -> None:
        from .redis_client import get_redis

        redis = get_redis()
        if redis is None:
            return
        try:
            key = self._presence_key(user_id)
            if redis.exists(key):
                redis.expire(key, PRESENCE_TTL_SECONDS)
            else:
                # Recover after Redis restart while socket still open
                redis.set(key, "1", ex=PRESENCE_TTL_SECONDS)
        except Exception as exc:
            logger.warning("Presence refresh failed user=%s: %s", user_id, exc)

    def is_user_online(self, user_id: int) -> bool:
        """True if user has an active WS on this worker or Redis presence key."""
        for meta in self.active.values():
            if meta.get("user_id") == user_id:
                return True
        from .redis_client import get_redis

        redis = get_redis()
        if redis is None:
            return False
        try:
            return bool(redis.exists(self._presence_key(user_id)))
        except Exception:
            return False

    def local_connection_count(self, user_id: int) -> int:
        return sum(1 for meta in self.active.values() if meta.get("user_id") == user_id)

    async def connect(self, websocket: WebSocket, user_id: int, role: str):
        await websocket.accept()
        self.active[websocket] = {"user_id": user_id, "role": role}
        self._mark_presence(user_id, delta=1)
        logger.info("WS connected user=%s role=%s total=%s", user_id, role, len(self.active))
        self._ensure_redis_listener()

    def disconnect(self, websocket: WebSocket):
        meta = self.active.pop(websocket, None)
        if meta and meta.get("user_id") is not None:
            uid = int(meta["user_id"])
            # Only decrement Redis when this was the last local socket for the user
            if self.local_connection_count(uid) == 0:
                self._mark_presence(uid, delta=-1)
        logger.info("WS disconnected total=%s", len(self.active))

    def _ensure_redis_listener(self):
        if not (settings.REDIS_URL or "").strip():
            return
        if self._redis_task and not self._redis_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._redis_task = loop.create_task(self._redis_listen_loop())

    async def _redis_listen_loop(self):
        while True:
            try:
                client = await self._ensure_async_redis()
                if client is None:
                    await asyncio.sleep(5)
                    continue
                pubsub = client.pubsub()
                await pubsub.subscribe(WS_CHANNEL)
                logger.info("WS Redis listener subscribed to %s", WS_CHANNEL)
                try:
                    async for raw in pubsub.listen():
                        if raw is None or raw.get("type") != "message":
                            continue
                        try:
                            envelope = json.loads(raw["data"])
                        except (TypeError, json.JSONDecodeError):
                            continue
                        await self._dispatch_envelope(envelope, from_redis=True)
                finally:
                    try:
                        await pubsub.aclose()
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("WS Redis listener error: %s; retry in 3s", exc)
                # Drop broken client so the next loop recreates the pool
                if self._async_redis is not None:
                    try:
                        await self._async_redis.aclose()
                    except Exception:
                        pass
                    self._async_redis = None
                await asyncio.sleep(3)

    async def _dispatch_envelope(self, envelope: dict[str, Any], *, from_redis: bool):
        kind = envelope.get("kind")
        message = envelope.get("message") or {}
        if kind == "broadcast":
            await self._send(self.active.keys(), message)
        elif kind == "users":
            user_ids = set(envelope.get("user_ids") or [])
            targets = [
                ws for ws, meta in self.active.items() if meta.get("user_id") in user_ids
            ]
            await self._send(targets, message)
        elif kind == "parties":
            await self._send_parties_local(
                message,
                app_user_id=envelope.get("app_user_id"),
                extra_user_ids=set(envelope.get("extra_user_ids") or []),
            )

    async def _publish(self, envelope: dict[str, Any]) -> bool:
        try:
            client = await self._ensure_async_redis()
            if client is None:
                return False
            await client.publish(WS_CHANNEL, json.dumps(envelope, ensure_ascii=False))
            return True
        except Exception as exc:
            logger.warning("WS Redis publish failed: %s", exc)
            # Force reconnect on next call
            if self._async_redis is not None:
                try:
                    await self._async_redis.aclose()
                except Exception:
                    pass
                self._async_redis = None
            return False

    async def _send(self, connections: Iterable[WebSocket], message: dict[str, Any]):
        payload = json.dumps(message, ensure_ascii=False)
        dead: list[WebSocket] = []
        for connection in list(connections):
            try:
                await connection.send_text(payload)
            except Exception as exc:
                logger.warning("WS send failed: %s", exc)
                dead.append(connection)
        for conn in dead:
            self.disconnect(conn)

    async def _send_parties_local(
        self,
        message: dict[str, Any],
        *,
        app_user_id: int | None,
        extra_user_ids: set[int],
    ):
        targets: list[WebSocket] = []
        for ws, meta in self.active.items():
            uid = meta.get("user_id")
            role = meta.get("role")
            if role in ("hr", "admin"):
                targets.append(ws)
            elif app_user_id is not None and uid == app_user_id:
                targets.append(ws)
            elif uid in extra_user_ids:
                targets.append(ws)
        await self._send(targets, message)

    async def broadcast(self, message: dict[str, Any]):
        envelope = {"kind": "broadcast", "message": message}
        published = await self._publish(envelope)
        if not published:
            await self._send(self.active.keys(), message)

    async def send_to_user_ids(self, message: dict[str, Any], user_ids: set[int]):
        envelope = {
            "kind": "users",
            "message": message,
            "user_ids": list(user_ids),
        }
        published = await self._publish(envelope)
        if not published:
            targets = [
                ws for ws, meta in self.active.items() if meta.get("user_id") in user_ids
            ]
            await self._send(targets, message)

    async def notify_application_parties(
        self,
        message: dict[str, Any],
        *,
        app_user_id: int | None,
        extra_user_ids: set[int] | None = None,
    ):
        """Manager/admin + владелец заявки (+ опционально другие user_id)."""
        extras = extra_user_ids or set()
        envelope = {
            "kind": "parties",
            "message": message,
            "app_user_id": app_user_id,
            "extra_user_ids": list(extras),
        }
        published = await self._publish(envelope)
        if not published:
            await self._send_parties_local(
                message, app_user_id=app_user_id, extra_user_ids=extras
            )


ws_manager = ConnectionManager()
