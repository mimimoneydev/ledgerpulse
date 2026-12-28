"""SHA-256 deterministic idempotency locks with TTL cache + DB uniqueness backstop."""
from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

from ..config import settings


def make_idempotency_key(*parts: Any) -> str:
    canonical = "|".join(str(p) for p in parts)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TTLIdempotencyStore:
    def __init__(self, default_ttl_seconds: int | None = None) -> None:
        self.default_ttl = default_ttl_seconds or settings.IDEMPOTENCY_TTL_SECONDS
        self._items: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    def _purge_expired(self) -> None:
        now = time.time()
        expired = [k for k, v in self._items.items() if v["expires_at"] <= now]
        for k in expired:
            self._items.pop(k, None)

    async def acquire(self, key: str, metadata: dict[str, Any] | None = None, ttl: int | None = None) -> bool:
        """Atomically claim an idempotency key. Returns False if already locked or completed."""
        async with self._lock:
            self._purge_expired()
            if key in self._items:
                return False
            self._items[key] = {
                "status": "IN_FLIGHT",
                "metadata": metadata or {},
                "result": None,
                "expires_at": time.time() + (ttl or self.default_ttl),
            }
            return True

    async def complete(self, key: str, result: dict[str, Any]) -> None:
        async with self._lock:
            if key in self._items:
                self._items[key]["status"] = "COMPLETED"
                self._items[key]["result"] = result

    async def release(self, key: str) -> None:
        """Release an IN_FLIGHT reservation after a hard pre-dispatch failure."""
        async with self._lock:
            item = self._items.get(key)
            if item and item["status"] == "IN_FLIGHT":
                self._items.pop(key, None)

    async def get(self, key: str) -> dict[str, Any] | None:
        async with self._lock:
            self._purge_expired()
            return self._items.get(key)

    async def active_count(self) -> int:
        async with self._lock:
            self._purge_expired()
            return len(self._items)


    async def clear_all(self) -> None:
        async with self._lock:
            self._items.clear()


idempotency_store = TTLIdempotencyStore()
