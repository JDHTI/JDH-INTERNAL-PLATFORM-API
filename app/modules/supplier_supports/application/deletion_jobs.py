"""Deleting supports in the background (2026-12-04).

The deletion has no limit since 2026-12-04 (BI: «que se puedan eliminar más de 2000 apoyos, sin
límite»). Measured on a scratch database, 15,000 supports took 38 seconds, and the
infrastructure proxy in front of the platform cuts a request at 30 seconds (a 504). So the
request answers at once (``procesando``) and the deletion runs in the background of the API
process, as the bulk load does (:mod:`bulk_jobs`); the screen asks for it until it ends:
``terminada`` with how many were deleted, or ``fallida`` with the reason.

The job lives in Redis for a day. The deletion is all or none in one transaction: one
interrupted by a restart deleted nothing, and after ``STALE_AFTER`` it shows as failed.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from app.core.errors import ApplicationError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_supports.application.bulk_jobs import (
    DONE,
    FAILED,
    PROCESSING,
    _start_in_background,
)
from app.modules.supplier_supports.application.deletions import SupportDeletionService

logger = logging.getLogger(__name__)

# Longer than any deletion should take (15,000 supports: 38 s on a scratch database).
STALE_AFTER = timedelta(minutes=30)


@dataclass(frozen=True)
class DeletionJob:
    """One deletion of supports sent to the background, and its outcome."""

    id: UUID
    status: str
    # Supports chosen one by one; a filter's are known only when it runs.
    chosen: int
    by_filter: bool
    created_by: str
    created_at: datetime
    finished_at: datetime | None = None
    # How many supports were deleted, once ``terminada``.
    deleted: int | None = None
    # Why it failed, once ``fallida``.
    error: str | None = None

    def as_json(self) -> str:
        return json.dumps(
            {
                **asdict(self),
                "id": str(self.id),
                "created_at": self.created_at.isoformat(),
                "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> DeletionJob:
        data = json.loads(text)
        return cls(
            **{
                **data,
                "id": UUID(data["id"]),
                "created_at": datetime.fromisoformat(data["created_at"]),
                "finished_at": (
                    datetime.fromisoformat(data["finished_at"]) if data["finished_at"] else None
                ),
            }
        )


class DeletionJobStore(Protocol):
    """Where the background deletions are kept while someone may ask for them."""

    async def save(self, job: DeletionJob) -> None: ...

    async def get(self, job_id: UUID) -> DeletionJob | None: ...


class SupportDeletionJobs:
    """Send deletions of supports to the background and tell how they went."""

    def __init__(
        self,
        deletions: SupportDeletionService,
        store: DeletionJobStore,
        start: Callable[[UUID, Awaitable[None]], None] = _start_in_background,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            deletions (SupportDeletionService): The deletion itself.
            store (DeletionJobStore): Keeps the jobs (Redis).
            start (Callable[[UUID, Awaitable[None]], None]): Runs the work in the background.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.deletions = deletions
        self.store = store
        self.start = start
        self.clock = clock

    async def submit(
        self,
        principal: Principal,
        items: Mapping[UUID, int | None],
        criteria: Mapping[str, Any] | None,
        reason: str,
    ) -> DeletionJob:
        """Check what can be told at once and start the deletion in the background.

        At once: whether the caller deletes, the reason and that something was chosen. The
        rest (a support that no longer exists, a stale version) comes in the job.

        Raises:
            ForbiddenError: The caller does not lead the area nor administers the platform.
            InvalidInputError: No reason, or nothing chosen.
        """

        if not await self.deletions.can_delete(principal):
            raise ForbiddenError(
                "Solo el líder del área y los administradores de la plataforma eliminan "
                "apoyos y solicitudes"
            )
        if not " ".join((reason or "").split()):
            raise InvalidInputError("Indica por qué se eliminan")
        if not items and criteria is None:
            raise InvalidInputError("Elige los apoyos o un filtro")
        job = DeletionJob(
            id=uuid4(),
            status=PROCESSING,
            chosen=len(items),
            by_filter=criteria is not None,
            created_by=principal.email,
            created_at=self.clock(),
        )
        await self.store.save(job)
        self.start(job.id, self.run(job, principal, dict(items), criteria, reason))
        return job

    async def run(
        self,
        job: DeletionJob,
        principal: Principal,
        items: Mapping[UUID, int | None],
        criteria: Mapping[str, Any] | None,
        reason: str,
    ) -> None:
        """Run the deletion and keep how many went, or why it failed. Never raises."""

        try:
            deleted = await self.deletions.delete_supports(principal, items, criteria, reason)
            done = replace(job, status=DONE, deleted=deleted, finished_at=self.clock())
        except ApplicationError as exc:
            # The same messages the direct deletion answers (a stale version, a support
            # already deleted, an empty filter).
            done = replace(job, status=FAILED, error=exc.detail, finished_at=self.clock())
        except Exception:
            logger.exception("supplier-supports: deletion job %s failed", job.id)
            done = replace(
                job,
                status=FAILED,
                error="No se pudieron eliminar los apoyos; no se borró ninguno, intenta de nuevo",
                finished_at=self.clock(),
            )
        try:
            await self.store.save(done)
        except Exception:
            logger.exception("supplier-supports: could not keep deletion job %s", job.id)

    async def get(self, principal: Principal, job_id: UUID) -> DeletionJob:
        """One deletion with its outcome, for whoever sent it (or an administrator).

        One still «procesando» past :data:`STALE_AFTER` was lost in a restart: it shows as
        failed, and deleted nothing (all or none).

        Raises:
            NotFoundError: No such deletion, it expired, or it is someone else's.
        """

        job = await self.store.get(job_id)
        if job is None or (
            job.created_by.lower() != principal.email.lower() and not principal.is_platform_admin
        ):
            raise NotFoundError("Eliminación no encontrada")
        if job.status == PROCESSING and self.clock() - job.created_at > STALE_AFTER:
            return replace(
                job,
                status=FAILED,
                error="La eliminación se interrumpió y no borró ningún apoyo; intenta de nuevo",
            )
        return job


__all__ = ["STALE_AFTER", "DeletionJob", "DeletionJobStore", "SupportDeletionJobs"]
