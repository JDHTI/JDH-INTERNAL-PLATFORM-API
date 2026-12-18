"""The bulk load of supports in the background (2026-12-04).

A 20,000-row file takes more than 30 seconds to check, and the infrastructure proxy in front of
the platform cuts a request at 30 seconds (the user saw a 504). So the upload answers at once
(``procesando``) and the load runs in the background of the API process; the screen asks for
it until it ends: ``terminada`` with the same report the direct load gives, or ``fallida`` with
the reason. A simulation writes nothing, as before.

The job lives in Redis for a day. A restart loses a load in progress: after ``STALE_AFTER`` it
shows as failed and can be uploaded again. An applied load is all or nothing in one
transaction, so an interrupted one wrote nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID, uuid4

from app.core.errors import ApplicationError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_supports.application.bulk import SupportBulkService

logger = logging.getLogger(__name__)

PROCESSING = "procesando"
DONE = "terminada"
FAILED = "fallida"
STATUSES = (PROCESSING, DONE, FAILED)
# Longer than any load should take; past it a job still «procesando» was lost in a restart.
STALE_AFTER = timedelta(minutes=15)
# Strong references to the running loads (asyncio keeps only weak ones).
_RUNNING: dict[UUID, asyncio.Task[None]] = {}


def _start_in_background(job_id: UUID, work: Awaitable[None]) -> None:
    task = asyncio.create_task(work, name=f"supplier-supports-bulk-{job_id}")  # type: ignore[arg-type]
    _RUNNING[job_id] = task
    task.add_done_callback(lambda _: _RUNNING.pop(job_id, None))


@dataclass(frozen=True)
class BulkJob:
    """One bulk load sent to the background, and its outcome."""

    id: UUID
    status: str
    apply: bool
    groups: bool
    filename: str
    size_bytes: int
    supplier_code: str | None
    created_by: str
    created_at: datetime
    finished_at: datetime | None = None
    # The load's report (as the direct load answers it), once ``terminada``.
    report: dict[str, Any] | None = None
    # Why it failed, once ``fallida``.
    error: str | None = None

    def as_json(self) -> str:
        return json.dumps(asdict(self), default=_plain)

    @classmethod
    def from_json(cls, text: str) -> BulkJob:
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


def _plain(value: Any) -> Any:
    """What ``json`` cannot write: ids and amounts as text, dates in ISO."""

    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID | Decimal):
        return str(value)
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


class BulkJobStore(Protocol):
    """Where the background loads are kept while someone may ask for them."""

    async def save(self, job: BulkJob) -> None: ...

    async def get(self, job_id: UUID) -> BulkJob | None: ...

    async def save_errors(self, job_id: UUID, content: bytes) -> None: ...

    async def get_errors(self, job_id: UUID) -> bytes | None: ...


@dataclass(frozen=True)
class BulkOptions:
    """What the load was asked for (as ``SupportBulkService.load`` takes it)."""

    apply: bool
    supplier_code: str | None
    sheet: str | None
    defaults: Mapping[str, Any]
    column_map: Mapping[str, Any]
    expire_missing: bool
    on_overlap: str | None
    groups: bool
    # Load the rows without errors and leave the others out (2026-12-09).
    skip_invalid: bool = False
    # The person confirmed the rows that create a global support (2026-12-18).
    confirm_global: bool = False


class SupportBulkJobs:
    """Send bulk loads of supports to the background and tell how they went."""

    def __init__(
        self,
        bulk: SupportBulkService,
        store: BulkJobStore,
        start: Callable[[UUID, Awaitable[None]], None] = _start_in_background,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            bulk (SupportBulkService): The load itself.
            store (BulkJobStore): Keeps the jobs (Redis).
            start (Callable[[UUID, Awaitable[None]], None]): Runs the work in the background.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.bulk = bulk
        self.store = store
        self.start = start
        self.clock = clock

    async def submit(
        self, principal: Principal, filename: str, content: bytes, options: BulkOptions
    ) -> BulkJob:
        """Take the file and start the load in the background.

        What can be told at once is: whether the caller manages the supports and whether the
        file is empty or too big. The rest (columns, rows, checks) comes in the job's report.

        Raises:
            ForbiddenError: The caller does not manage the supports.
            InvalidInputError: An empty file, or one over the size limit.
        """

        if not await self.bulk.supports.can_manage(principal):
            raise ForbiddenError("No tienes permiso para gestionar apoyos de proveedores")
        if not content:
            raise InvalidInputError("El archivo está vacío")
        if len(content) > self.bulk.max_upload_bytes:
            raise InvalidInputError(
                f"El archivo supera el máximo de {self.bulk.max_upload_bytes // (1024 * 1024)} MB"
            )
        job = BulkJob(
            id=uuid4(),
            status=PROCESSING,
            apply=options.apply,
            groups=options.groups,
            filename=(filename or "archivo")[:255],
            size_bytes=len(content),
            supplier_code=options.supplier_code,
            created_by=principal.email,
            created_at=self.clock(),
        )
        await self.store.save(job)
        self.start(job.id, self.run(job, principal, content, options))
        return job

    async def run(
        self, job: BulkJob, principal: Principal, content: bytes, options: BulkOptions
    ) -> None:
        """Run the load and keep its report, or why it failed. Never raises."""

        try:
            report, errors = await self.bulk.load_with_errors(
                principal,
                job.filename,
                content,
                apply=options.apply,
                supplier_code=options.supplier_code,
                sheet=options.sheet,
                defaults=options.defaults,
                column_map=options.column_map,
                expire_missing=options.expire_missing,
                on_overlap=options.on_overlap,
                groups=options.groups,
                skip_invalid=options.skip_invalid,
                confirm_global=options.confirm_global,
            )
            if errors is not None:
                try:
                    await self.store.save_errors(job.id, errors)
                except Exception:
                    logger.exception("supplier-supports: could not keep job %s errors", job.id)
                    report = replace(report, has_errors_file=False)
            elif report.has_errors_file:
                report = replace(report, has_errors_file=False)
            done = replace(
                job,
                status=DONE,
                report=json.loads(json.dumps(asdict(report), default=_plain)),
                finished_at=self.clock(),
            )
        except ApplicationError as exc:
            # The same messages the direct load answers (a bad column, rows over the limit,
            # the DWH down when applying).
            done = replace(job, status=FAILED, error=exc.detail, finished_at=self.clock())
        except Exception:
            logger.exception("supplier-supports: bulk job %s failed", job.id)
            done = replace(
                job,
                status=FAILED,
                error="No se pudo procesar el archivo; intenta de nuevo",
                finished_at=self.clock(),
            )
        try:
            await self.store.save(done)
        except Exception:
            logger.exception("supplier-supports: could not keep bulk job %s", job.id)

    async def get(self, principal: Principal, job_id: UUID) -> BulkJob:
        """One load with its report, for whoever sent it (or an administrator).

        A load still «procesando» past :data:`STALE_AFTER` was lost in a restart: it shows as
        failed.

        Raises:
            NotFoundError: No such load, it expired, or it is someone else's.
        """

        job = await self.store.get(job_id)
        if job is None or (
            job.created_by.lower() != principal.email.lower() and not principal.is_platform_admin
        ):
            raise NotFoundError("Carga no encontrada; súbela de nuevo")
        if job.status == PROCESSING and self.clock() - job.created_at > STALE_AFTER:
            return replace(job, status=FAILED, error="La carga se interrumpió; súbela de nuevo")
        return job

    async def errors(self, principal: Principal, job_id: UUID) -> bytes:
        """The rows with errors of a finished load as an ``.xlsx`` (2026-12-09): the file's
        header and cells as they came plus «Errores», to fix and upload again.

        Raises:
            NotFoundError: No such load (or someone else's), or it had no errors, or it
                expired (a day).
        """

        job = await self.get(principal, job_id)
        content = await self.store.get_errors(job.id) if job.status == DONE else None
        if content is None:
            raise NotFoundError("Esa carga no tiene filas con error para descargar")
        return content


__all__ = [
    "DONE",
    "FAILED",
    "PROCESSING",
    "STALE_AFTER",
    "BulkJob",
    "BulkJobStore",
    "BulkOptions",
    "SupportBulkJobs",
]
