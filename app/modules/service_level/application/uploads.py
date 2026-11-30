"""The upload of the area's workbook of pending lines: carries its reasons into the platform.

A month's workbook is about 190,000 rows and takes about a minute to read, more than a request
may wait, so the upload answers at once (``procesando``) and runs in the background of the API
process; the screen asks for it until it ends (``terminada`` or ``fallida``). A simulation
(``apply=false``) writes nothing and says what would change. A restart loses an upload in
progress: after ``STALE_AFTER`` it shows as failed and can be uploaded again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import PurePath
from uuid import UUID, uuid4

from app.core.errors import InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.service_level.application.access import ServiceLevelAccess
from app.modules.service_level.domain.modules import PENDING_ORDERS
from app.modules.service_level.domain.ports import ServiceLevelRepository
from app.modules.service_level.domain.uploads import (
    DONE,
    FAILED,
    PROCESSING,
    ReadWorkbook,
    ReasonUpload,
    plan_upload,
)

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=30)
EXTENSIONS = (".xlsx", ".xlsm")
UPLOADS_LISTED = 20
# Strong references to the running uploads (asyncio keeps only weak ones).
_RUNNING: dict[UUID, asyncio.Task[None]] = {}


def _start_in_background(upload_id: UUID, work: Awaitable[None]) -> None:
    task = asyncio.create_task(work, name=f"service-level-upload-{upload_id}")  # type: ignore[arg-type]
    _RUNNING[upload_id] = task
    task.add_done_callback(lambda _: _RUNNING.pop(upload_id, None))


class ReasonUploadService:
    """Uploads of the area's workbook (``pendientes-pedidos: manage``)."""

    def __init__(
        self,
        repository: ServiceLevelRepository,
        access: ServiceLevelAccess,
        reader: Callable[[bytes], ReadWorkbook],
        max_upload_bytes: int,
        start: Callable[[UUID, Awaitable[None]], None] = _start_in_background,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            repository (ServiceLevelRepository): The lines, the reasons and the uploads.
            access (ServiceLevelAccess): Who manages the pending lines.
            reader (Callable[[bytes], ReadWorkbook]): Reads the workbook's rows.
            max_upload_bytes (int): Largest workbook taken.
            start (Callable[[UUID, Awaitable[None]], None]): Runs the work in the background.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.repository = repository
        self.access = access
        self.reader = reader
        self.max_upload_bytes = max_upload_bytes
        self.start = start
        self.clock = clock

    async def upload(
        self,
        principal: Principal,
        filename: str,
        content: bytes,
        *,
        apply: bool,
        overwrite: bool,
    ) -> ReasonUpload:
        """Take the workbook and start applying it in the background.

        Raises:
            ForbiddenError: The caller does not manage the pending lines.
            InvalidInputError: Not an .xlsx, empty or too large.
        """

        await self.access.require_manage(
            principal, PENDING_ORDERS, "No tienes permiso para cargar motivos"
        )
        name = PurePath(filename or "").name or "pedidos.xlsx"
        if not name.lower().endswith(EXTENSIONS):
            raise InvalidInputError("Sube el libro de Excel del área (.xlsx)")
        if not content:
            raise InvalidInputError("El archivo está vacío")
        if len(content) > self.max_upload_bytes:
            limit = self.max_upload_bytes // (1024 * 1024)
            raise InvalidInputError(f"El archivo pasa de {limit} MB")
        upload = ReasonUpload(
            id=uuid4(),
            filename=name[:255],
            size_bytes=len(content),
            apply=apply,
            overwrite=overwrite,
            status=PROCESSING,
            report=None,
            error=None,
            uploaded_by=principal.email,
            created_at=self.clock(),
            finished_at=None,
        )
        await self.repository.create_upload(upload)
        self.start(upload.id, self.process(upload, content))
        return upload

    async def process(self, upload: ReasonUpload, content: bytes) -> None:
        """Read the workbook, pair its rows with the lines and write the reasons (if applied).

        Never raises: a failure is stored on the upload.
        """

        try:
            read = await asyncio.to_thread(self.reader, content)
            documents = sorted({row.document for row in read.with_reason})
            lines = await self.repository.lines_for_documents(documents)
            plan = plan_upload(
                read,
                lines,
                await self.repository.reasons(include_inactive=True),
                overwrite=upload.overwrite,
                copied_months=await self.repository.loaded_months(),
            )
            if upload.apply:
                now = self.clock()
                for reason_id, keys in plan.assignments.items():
                    await self.repository.set_reasons(
                        keys, reason_id, None, upload.uploaded_by, now
                    )
            await self.repository.finish_upload(
                upload.id, DONE, plan.report.as_dict(), None, self.clock()
            )
        except InvalidInputError as exc:
            await self._fail(upload.id, str(exc))
        except Exception:
            logger.exception("service-level: upload %s failed", upload.id)
            await self._fail(upload.id, "No se pudo procesar el archivo; intenta de nuevo")

    async def _fail(self, upload_id: UUID, message: str) -> None:
        try:
            await self.repository.finish_upload(upload_id, FAILED, None, message, self.clock())
        except Exception:
            logger.exception("service-level: could not mark upload %s failed", upload_id)

    def _shown(self, upload: ReasonUpload) -> ReasonUpload:
        """An upload lost in a restart shows as failed."""

        if upload.status == PROCESSING and self.clock() - upload.created_at > STALE_AFTER:
            return replace(upload, status=FAILED, error="La carga se interrumpió; súbela de nuevo")
        return upload

    async def get(self, upload_id: UUID) -> ReasonUpload:
        """One upload with its report.

        Raises:
            NotFoundError: No such upload.
        """

        upload = await self.repository.get_upload(upload_id)
        if upload is None:
            raise NotFoundError("Carga no encontrada")
        return self._shown(upload)

    async def list(self) -> list[ReasonUpload]:
        """The last uploads, the newest first."""

        return [self._shown(item) for item in await self.repository.uploads(UPLOADS_LISTED)]


__all__ = ["EXTENSIONS", "STALE_AFTER", "ReasonUploadService"]
