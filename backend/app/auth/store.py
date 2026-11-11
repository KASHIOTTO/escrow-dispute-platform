"""Short-lived auth state: single-use SIWE nonces and revoked JWT ids.

Redis is used when REDIS_URL is set, so every API worker shares the same nonces and revocations; otherwise an
in-process store is used (fine for a single uvicorn process and for tests).
"""
from __future__ import annotations
import secrets
import string
import time
from functools import lru_cache
from typing import Protocol
from app.core.config import env_str

_NONCE_ALPHABET = string.ascii_letters + string.digits


def new_nonce(length: int = 24) -> str:
    """EIP-4361 nonce: alphanumeric, >= 8 chars. 24 chars from a 62-symbol alphabet is ~143 bits."""
    return "".join(secrets.choice(_NONCE_ALPHABET) for _ in range(length))


class AuthStore(Protocol):
    async def put_nonce(self, nonce: str, ttl_seconds: int) -> None: ...
    async def consume_nonce(self, nonce: str) -> bool: ...
    async def revoke(self, jti: str, expires_at: int) -> None: ...
    async def is_revoked(self, jti: str) -> bool: ...
    async def hit(self, key: str, window_seconds: int) -> int: ...


class MemoryAuthStore:
    def __init__(self) -> None:
        self._nonces: dict[str, float] = {}
        self._revoked: dict[str, float] = {}
        self._hits: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, window_seconds: int) -> int:
        """Count an attempt for `key`; the counter resets `window_seconds` after the first attempt."""
        count, expires = self._hits.get(key, (0, 0.0))
        now = time.time()
        if expires <= now:
            count, expires = 0, now + window_seconds
        self._hits[key] = (count + 1, expires)
        return count + 1

    @staticmethod
    def _prune(entries: dict[str, float]) -> None:
        now = time.time()
        for key in [k for k, exp in entries.items() if exp <= now]:
            entries.pop(key, None)

    async def put_nonce(self, nonce: str, ttl_seconds: int) -> None:
        self._prune(self._nonces)
        self._nonces[nonce] = time.time() + ttl_seconds

    async def consume_nonce(self, nonce: str) -> bool:
        expires = self._nonces.pop(nonce, None)  # pop is atomic within the event loop
        return expires is not None and expires > time.time()

    async def revoke(self, jti: str, expires_at: int) -> None:
        self._prune(self._revoked)
        self._revoked[jti] = float(expires_at)

    async def is_revoked(self, jti: str) -> bool:
        expires = self._revoked.get(jti)
        return expires is not None and expires > time.time()


class RedisAuthStore:
    def __init__(self, redis_url: str, prefix: str = "auth") -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(redis_url, decode_responses=True)
        self._prefix = prefix

    async def put_nonce(self, nonce: str, ttl_seconds: int) -> None:
        await self._redis.set(f"{self._prefix}:nonce:{nonce}", "1", ex=ttl_seconds, nx=True)

    async def consume_nonce(self, nonce: str) -> bool:
        # DEL is atomic: of two concurrent sign-ins with the same nonce only one gets 1.
        return await self._redis.delete(f"{self._prefix}:nonce:{nonce}") == 1

    async def revoke(self, jti: str, expires_at: int) -> None:
        ttl = max(1, int(expires_at - time.time()))
        await self._redis.set(f"{self._prefix}:revoked:{jti}", "1", ex=ttl)

    async def is_revoked(self, jti: str) -> bool:
        return bool(await self._redis.exists(f"{self._prefix}:revoked:{jti}"))

    async def hit(self, key: str, window_seconds: int) -> int:
        name = f"{self._prefix}:hits:{key}"
        count = await self._redis.incr(name)
        if count == 1:
            await self._redis.expire(name, window_seconds)
        return int(count)

    async def close(self) -> None:
        await self._redis.aclose()


@lru_cache(maxsize=None)
def _store_for(redis_url: str) -> AuthStore:
    return RedisAuthStore(redis_url) if redis_url else MemoryAuthStore()


def get_auth_store() -> AuthStore:
    """FastAPI dependency (overridable in tests)."""
    return _store_for(env_str("AUTH_REDIS_URL") or env_str("REDIS_URL"))