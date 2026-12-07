"""The refreshes of the DWH masters in PostgreSQL."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFoundError
from app.infrastructure.database import Database
from app.modules.masters_refresh.domain.entities import (
    OPEN_STATUSES,
    MasterRefresh,
    RefreshStatus,
)
from app.modules.masters_refresh.infrastructure.models import MasterRefreshModel

M = MasterRefreshModel
_FIELDS = (
    "master",
    "sequence",
    "requested_by",
    "requested_by_id",
    "requested_at",
    "launched_at",
    "dwh_requested_at",
    "joined",
    "corrida_id",
    "started_at",
    "data_ready_at",
    "finished_at",
    "duration_s",
    "exit_code",
    "error",
    "notified_at",
)


def _refresh(model: MasterRefreshModel) -> MasterRefresh:
    return MasterRefresh(
        id=model.id,
        status=RefreshStatus(model.status),
        follow_up_jobs=tuple(model.follow_up_jobs or ()),
        **{name: getattr(model, name) for name in _FIELDS},
    )


def _write(model: MasterRefreshModel, refresh: MasterRefresh) -> None:
    for name in _FIELDS:
        setattr(model, name, getattr(refresh, name))
    model.status = refresh.status.value
    model.follow_up_jobs = list(refresh.follow_up_jobs)


class SqlAlchemyRefreshRepository:
    """Every refresh asked for, at most one open per master."""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def add(self, refresh: MasterRefresh) -> MasterRefresh:
        model = M(id=refresh.id)
        _write(model, refresh)
        async with self.database.session_factory() as session:
            session.add(model)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError(
                    f"{refresh.master} ya tiene una actualización en curso"
                ) from exc
        return refresh

    async def save(self, refresh: MasterRefresh) -> MasterRefresh:
        async with self.database.session_factory() as session, session.begin():
            model = await session.get(M, refresh.id)
            if model is None:
                raise NotFoundError("Actualización no encontrada")
            _write(model, refresh)
        return refresh

    async def open(self) -> list[MasterRefresh]:
        statuses = [status.value for status in OPEN_STATUSES]
        query = select(M).where(M.status.in_(statuses)).order_by(M.requested_at)
        async with self.database.session_factory() as session:
            models = (await session.execute(query)).scalars().all()
        return [_refresh(model) for model in models]

    async def history(self, limit: int) -> list[MasterRefresh]:
        query = select(M).order_by(M.requested_at.desc()).limit(limit)
        async with self.database.session_factory() as session:
            models = (await session.execute(query)).scalars().all()
        return [_refresh(model) for model in models]

    async def last_success(self, master: str) -> MasterRefresh | None:
        query = (
            select(M)
            .where(M.master == master, M.status == RefreshStatus.EXITOSA.value)
            .order_by(M.requested_at.desc())
            .limit(1)
        )
        async with self.database.session_factory() as session:
            model = (await session.execute(query)).scalars().first()
        return _refresh(model) if model is not None else None


class JobFollowUp:
    """Queues a platform job by hand (``JobService.request_run``) after a refresh."""

    def __init__(self, jobs) -> None:
        """Create it.

        Args:
            jobs: ``JobService`` (``request_run(key, triggered_by)``).
        """

        self.jobs = jobs

    async def queue(self, job: str, triggered_by: str) -> bool:
        try:
            await self.jobs.request_run(job, triggered_by)
        except (ConflictError, NotFoundError):
            # Jobs off, the job already open (it reads the fresh data anyway) or not wired.
            return False
        return True


__all__ = ["JobFollowUp", "SqlAlchemyRefreshRepository"]
