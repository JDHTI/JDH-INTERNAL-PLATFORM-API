"""Background loop that follows the refreshes of the DWH masters until they end."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from app.modules.masters_refresh.application.service import MasterRefreshService

logger = logging.getLogger(__name__)


class MastersRefreshWorker:
    """Every ``poll_seconds``, move the open refreshes forward (launch, read, close, notify).

    With nothing open each tick is one small query. The API runs as one instance; the table
    allows one open refresh per master, so two loops would never launch a master twice.
    """

    def __init__(self, service: Callable[[], MasterRefreshService], poll_seconds: float) -> None:
        """Create the worker.

        Args:
            service (Callable[[], MasterRefreshService]): Builds the service for each tick.
            poll_seconds (float): Seconds between ticks.
        """

        self._service = service
        self._poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        """Start looping in the background."""

        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="masters-refresh")

    async def stop(self) -> None:
        """Cancel the loop and wait for it to end."""

        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                changed = await self._service().advance()
                if changed:
                    logger.info("Masters refresh: %s refresh(es) moved forward", changed)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Masters refresh: a tick failed; the loop goes on")
            await asyncio.sleep(self._poll_seconds)


__all__ = ["MastersRefreshWorker"]
