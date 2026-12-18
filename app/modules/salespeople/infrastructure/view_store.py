"""The active commercial views, kept in Redis with their own expiry (2026-12-18)."""

from __future__ import annotations

from uuid import UUID

from app.infrastructure.redis import RedisClient

KEY = "commercial-view:{id}"


class RedisViewStore:
    """``ViewStore`` over the platform's Redis, one key per real user."""

    def __init__(self, redis: RedisClient) -> None:
        self.redis = redis

    async def get(self, actor_id: UUID) -> str | None:
        value = await self.redis.get(KEY.format(id=actor_id))
        return str(value) if value else None

    async def save(self, actor_id: UUID, text: str, ttl: int) -> None:
        await self.redis.set(KEY.format(id=actor_id), text, ttl=ttl)

    async def delete(self, actor_id: UUID) -> None:
        await self.redis.delete(KEY.format(id=actor_id))


__all__ = ["RedisViewStore"]
