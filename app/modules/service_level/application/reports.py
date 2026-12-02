"""The Excel report of Nivel de servicio, written in the background (2026-12-02).

A month is about 190,000 lines and its workbook takes more than a minute, more than a request
may wait. Asking for it answers at once (``procesando``); the API process writes it, keeps it in
the bucket (``service-level/reports/<id>.xlsx``) and marks it ``terminado`` (or ``fallido``);
the screen asks until then and downloads it. Reports are kept ``RETENTION`` and then forgotten,
file included. A restart loses a report in progress: after ``STALE_AFTER`` it shows as failed.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.service_level.application.service import ServiceLevelService
from app.modules.service_level.domain.entities import LineFilters
from app.modules.service_level.domain.ports import ObjectStorage, ServiceLevelRepository
from app.modules.service_level.domain.reports import DONE, FAILED, PROCESSING, ReportJob

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=30)
RETENTION = timedelta(days=7)
REPORTS_LISTED = 20
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Strong references to the running reports (asyncio keeps only weak ones).
_RUNNING: dict[UUID, asyncio.Task[None]] = {}


def _start_in_background(report_id: UUID, work: Awaitable[None]) -> None:
    task = asyncio.create_task(work, name=f"service-level-report-{report_id}")  # type: ignore[arg-type]
    _RUNNING[report_id] = task
    task.add_done_callback(lambda _: _RUNNING.pop(report_id, None))


def _asked(filters: LineFilters) -> dict:
    """The filters of a report beyond its period, as JSON (only the ones given)."""

    values = asdict(filters)
    values.pop("since")
    values.pop("until")
    return {
        name: str(value) if name == "reason_id" else value
        for name, value in values.items()
        if value not in (None, False, "")
    }


class ReportService:
    """The Excel reports (``pendientes-pedidos``: read)."""

    def __init__(
        self,
        service: ServiceLevelService,
        repository: ServiceLevelRepository,
        storage: ObjectStorage,
        start: Callable[[UUID, Awaitable[None]], None] = _start_in_background,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            service (ServiceLevelService): Checks the filters and writes the workbook.
            repository (ServiceLevelRepository): The reports asked for.
            storage (ObjectStorage): The bucket the workbooks are kept in.
            start (Callable[[UUID, Awaitable[None]], None]): Runs the work in the background.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.service = service
        self.repository = repository
        self.storage = storage
        self.start = start
        self.clock = clock

    async def request(self, principal: Principal, filters: LineFilters) -> ReportJob:
        """Ask for the report of the filters; it is written in the background.

        Raises:
            InvalidInputError: Bad period or class.
        """

        self.service.period(filters.since, filters.until)
        await self._forget_old()
        report = ReportJob(
            id=uuid4(),
            since=filters.since,
            until=filters.until,
            filters=_asked(filters),
            status=PROCESSING,
            file_name=None,
            storage_key=None,
            lines=None,
            size_bytes=None,
            error=None,
            requested_by=principal.email,
            created_at=self.clock(),
            finished_at=None,
        )
        await self.repository.create_report(report)
        self.start(report.id, self.build(report.id, filters))
        return report

    async def build(self, report_id: UUID, filters: LineFilters) -> None:
        """Write the workbook and keep it. Never raises: a failure is stored on the report."""

        try:
            name, content, lines = await self.service.report(filters)
            key = f"service-level/reports/{report_id}.xlsx"
            await self.storage.put_object(key, content, _XLSX)
            await self.repository.finish_report(
                report_id,
                DONE,
                self.clock(),
                file_name=name,
                storage_key=key,
                lines=lines,
                size_bytes=len(content),
            )
        except InvalidInputError as exc:
            await self._fail(report_id, str(exc))
        except Exception:
            logger.exception("service-level: report %s failed", report_id)
            await self._fail(report_id, "No se pudo generar el reporte; intenta de nuevo")

    async def _fail(self, report_id: UUID, message: str) -> None:
        try:
            await self.repository.finish_report(report_id, FAILED, self.clock(), error=message)
        except Exception:
            logger.exception("service-level: could not mark report %s failed", report_id)

    async def _forget_old(self) -> None:
        try:
            keys = await self.repository.drop_reports(self.clock() - RETENTION)
            for key in keys:
                await self.storage.delete_object(key)
        except Exception:
            logger.warning("service-level: old reports could not be cleaned up", exc_info=True)

    def _shown(self, report: ReportJob) -> ReportJob:
        """A report lost in a restart shows as failed."""

        if report.status == PROCESSING and self.clock() - report.created_at > STALE_AFTER:
            return replace(
                report, status=FAILED, error="El reporte se interrumpió; pídelo de nuevo"
            )
        return report

    async def _own(self, principal: Principal, report_id: UUID) -> ReportJob:
        report = await self.repository.get_report(report_id)
        if report is None:
            raise NotFoundError("Reporte no encontrado")
        if report.requested_by != principal.email and not principal.is_platform_admin:
            raise ForbiddenError("El reporte es de otra persona")
        return self._shown(report)

    async def get(self, principal: Principal, report_id: UUID) -> ReportJob:
        """One of the caller's reports.

        Raises:
            NotFoundError: No such report.
            ForbiddenError: Another person asked for it.
        """

        return await self._own(principal, report_id)

    async def list(self, principal: Principal) -> list[ReportJob]:
        """The caller's last reports, the newest first."""

        return [
            self._shown(item)
            for item in await self.repository.reports(principal.email, REPORTS_LISTED)
        ]

    async def file(self, principal: Principal, report_id: UUID) -> tuple[str, bytes]:
        """The workbook of a finished report.

        Raises:
            NotFoundError: No such report, or it is not finished.
            ForbiddenError: Another person asked for it.
        """

        report = await self._own(principal, report_id)
        if report.status != DONE or not report.storage_key:
            raise NotFoundError("El reporte todavía no está listo")
        return report.file_name or "Nivel de servicio.xlsx", await self.storage.get_object(
            report.storage_key
        )


__all__ = ["RETENTION", "STALE_AFTER", "ReportService"]
