"""The background deletions of supports, kept in Redis for a day (2026-12-04)."""

from __future__ import annotations

from uuid import UUID

from app.infrastructure.redis import RedisClient
from app.modules.supplier_supports.application.deletion_jobs import DeletionJob

KEY = "supplier-supports:delete-job:{id}"
TTL_SECONDS = 24 * 3600


class RedisDeletionJobStore:
    """``DeletionJobStore`` over the platform's Redis."""

    def __init__(self, redis: RedisClient, ttl: int = TTL_SECONDS) -> None:
        self.redis = redis
        self.ttl = ttl

    async def save(self, job: DeletionJob) -> None:
        await self.redis.set(KEY.format(id=job.id), job.as_json(), ttl=self.ttl)

    async def get(self, job_id: UUID) -> DeletionJob | None:
        text = await self.redis.get(KEY.format(id=job_id))
        return DeletionJob.from_json(text) if text else None


__all__ = ["RedisDeletionJobStore"]
