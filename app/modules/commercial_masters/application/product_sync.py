"""«Actualizar productos» in the products master (2026-12-22).

Whoever manages the masters copies the products and their commercial suppliers from the DWH
(``consumo.productos``) when they need them, with the job that does it every day
(``commercial-sync-products``). It brings what the DWH has now: a product just created in SIESA
reaches the DWH with its own load, or with «Actualización de maestros».
"""

from __future__ import annotations

from typing import Protocol

from app.core.errors import ConflictError, ForbiddenError
from app.modules.identity.domain.principal import Principal
from app.modules.jobs.domain.entities import JobRun

PRODUCTS_JOB = "commercial-sync-products"


class Jobs(Protocol):
    """The background jobs (:class:`JobService`)."""

    async def request_run(self, key: str, triggered_by: str | None) -> JobRun: ...

    async def history(self, job: str | None, limit: int) -> list[JobRun]: ...


class Managers(Protocol):
    async def is_manager(self, principal: Principal) -> bool: ...


class ProductSyncService:
    """Copy the products from the DWH on demand, and follow the copy."""

    def __init__(self, jobs: Jobs, managers: Managers) -> None:
        """Create the service.

        Args:
            jobs (Jobs): Queues the job and keeps its runs.
            managers (Managers): Who manages the masters.
        """

        self.jobs = jobs
        self.managers = managers

    async def latest(self) -> JobRun | None:
        """The newest copy, by hand or the daily one."""

        runs = await self.jobs.history(PRODUCTS_JOB, 1)
        return runs[0] if runs else None

    async def start(self, principal: Principal) -> JobRun:
        """Queue the copy and answer at once: it runs in the background.

        Raises:
            ForbiddenError: The caller does not manage the masters.
            ConflictError: A copy is queued or running, or the background jobs are off.
        """

        if not await self.managers.is_manager(principal):
            raise ForbiddenError("No tienes permiso para actualizar los productos")
        try:
            return await self.jobs.request_run(PRODUCTS_JOB, principal.email)
        except ConflictError as exc:
            latest = await self.latest()
            if latest is not None and latest.finished_at is None:
                raise ConflictError("Ya se están actualizando los productos") from exc
            raise


__all__ = ["PRODUCTS_JOB", "ProductSyncService"]
