"""The background bulk loads of supports, kept in Redis for a day (2026-12-04)."""

from __future__ import annotations

import base64
from uuid import UUID

from app.infrastructure.redis import RedisClient
from app.modules.supplier_supports.application.bulk_jobs import BulkJob

KEY = "supplier-supports:bulk-job:{id}"
# The rows with errors of a load (an .xlsx), as base64 text: the client may decode to text.
ERRORS_KEY = "supplier-supports:bulk-job:{id}:errors"
# Long enough to read the result the next morning; the load's own trace stays in the database.
TTL_SECONDS = 24 * 3600


class RedisBulkJobStore:
    """``BulkJobStore`` over the platform's Redis (persisted: a restart keeps the jobs)."""

    def __init__(self, redis: RedisClient, ttl: int = TTL_SECONDS) -> None:
        self.redis = redis
        self.ttl = ttl

    async def save(self, job: BulkJob) -> None:
        await self.redis.set(KEY.format(id=job.id), job.as_json(), ttl=self.ttl)

    async def get(self, job_id: UUID) -> BulkJob | None:
        text = await self.redis.get(KEY.format(id=job_id))
        return BulkJob.from_json(text) if text else None

    async def save_errors(self, job_id: UUID, content: bytes) -> None:
        encoded = base64.b64encode(content).decode("ascii")
        await self.redis.set(ERRORS_KEY.format(id=job_id), encoded, ttl=self.ttl)

    async def get_errors(self, job_id: UUID) -> bytes | None:
        text = await self.redis.get(ERRORS_KEY.format(id=job_id))
        if not text:
            return None
        return base64.b64decode(text if isinstance(text, bytes | str) else str(text))


__all__ = ["RedisBulkJobStore"]
