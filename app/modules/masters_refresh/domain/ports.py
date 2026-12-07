"""What the refresh service needs from the outside."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.masters_refresh.domain.entities import (
    LaunchResult,
    MasterRefresh,
    SequenceStatus,
)


class Policy(Protocol):
    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...


class SequenceLauncher(Protocol):
    """``dwh-api``: launches a DWH sequence and reports it."""

    @property
    def configured(self) -> bool: ...

    async def launch(self, sequence: str) -> LaunchResult:
        """Raises ``NotFoundError`` for a sequence the DWH does not offer and
        ``DependencyUnavailableError`` when it cannot be reached or fails."""
        ...

    async def state(self, sequence: str) -> SequenceStatus:
        """Raises like :meth:`launch`."""
        ...


class RefreshRepository(Protocol):
    async def add(self, refresh: MasterRefresh) -> MasterRefresh:
        """Raises ``ConflictError`` when the master already has an open refresh."""
        ...

    async def save(self, refresh: MasterRefresh) -> MasterRefresh: ...

    async def open(self) -> list[MasterRefresh]:
        """Open refreshes, oldest first."""
        ...

    async def history(self, limit: int) -> list[MasterRefresh]:
        """Latest first."""
        ...

    async def last_success(self, master: str) -> MasterRefresh | None: ...


class Bell(Protocol):
    async def ring(
        self, user_ids: list[UUID], key: str, title: str, summary: str, path: str
    ) -> None: ...


class FollowUp(Protocol):
    """Queues a platform job (``app/modules/jobs``) by its key."""

    async def queue(self, job: str, triggered_by: str) -> bool:
        """``True`` when queued; ``False`` when jobs are off or it was already open."""
        ...


__all__ = ["Bell", "FollowUp", "Policy", "RefreshRepository", "SequenceLauncher"]
