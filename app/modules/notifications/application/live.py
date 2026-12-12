"""Live channel of the bells: a new notice shows up while the person has the platform open.

One topic per user (``notifications:user:{id}``) on the shared Redis broker. The database is
the truth and the socket only tells: Redis pub/sub does not replay, so on ``hello`` and on
``sync.required`` the client refetches the feed; a notice is never lost, only its immediacy.

Cost per open socket is kept near zero: no presence in Redis, no database session held, a
ping that touches neither. Only the handshake queries the database (the session and the
unread count), behind a semaphore so a reconnection storm after a deploy cannot drain the
pool. Each process caps the sockets of one user (several tabs).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from app.modules.notifications.domain.ports import LiveChannel, LiveSubscription

logger = logging.getLogger(__name__)


def user_topic(user_id: UUID) -> str:
    """The topic of one user's bells."""

    return f"notifications:user:{user_id}"


class TooManyConnections(Exception):
    """The user already holds the most sockets this process allows."""


class NotificationLive:
    """Publish bell events to users and run their sockets (one instance per process)."""

    def __init__(
        self,
        channel: LiveChannel,
        enabled: bool = True,
        max_per_user: int = 8,
        idle_seconds: int = 60,
        ping_seconds: int = 25,
        handshakes: int = 10,
    ) -> None:
        """Create the live channel.

        Args:
            channel (LiveChannel): Cross-process topics (Redis).
            enabled (bool): Whether sockets are accepted; publishing goes on either way.
            max_per_user (int): Sockets one user may hold in this process.
            idle_seconds (int): A socket without a message for this long is closed.
            ping_seconds (int): How often the client should ping (told in ``hello``).
            handshakes (int): Handshakes that may query the database at once.
        """

        self.channel = channel
        self.enabled = enabled
        self.max_per_user = max_per_user
        self.idle_seconds = idle_seconds
        self.ping_seconds = ping_seconds
        self._handshakes = asyncio.Semaphore(max(1, handshakes))
        self._open: dict[UUID, int] = {}

    async def publish(self, user_ids: Iterable[UUID], event: dict[str, Any]) -> None:
        """Send the same event to several users; a failure is logged, never raised.

        Args:
            user_ids (Iterable[UUID]): The users.
            event (dict[str, Any]): JSON-ready event.
        """

        await self.publish_each({user_id: event for user_id in user_ids})

    async def publish_each(self, events: dict[UUID, dict[str, Any]]) -> None:
        """Send each user their own event; a failure is logged, never raised.

        The bell keeps the notice whatever happens here: the client refetches on its next
        ``hello`` or ``sync.required``.

        Args:
            events (dict[UUID, dict[str, Any]]): User -> JSON-ready event.
        """

        if not events:
            return
        results = await asyncio.gather(
            *(self.channel.publish(user_topic(user), event) for user, event in events.items()),
            return_exceptions=True,
        )
        failed = sum(1 for result in results if isinstance(result, BaseException))
        if failed:
            logger.warning(
                "Live bell event %s missed %d of %d users", _kind(events), failed, len(results)
            )

    @asynccontextmanager
    async def handshake(self) -> AsyncIterator[None]:
        """Hold one of the handshake slots while the socket queries the database."""

        async with self._handshakes:
            yield

    def open_sockets(self, user_id: UUID) -> int:
        """Sockets the user holds in this process."""

        return self._open.get(user_id, 0)

    @asynccontextmanager
    async def connect(self, user_id: UUID) -> AsyncIterator[LiveSubscription]:
        """Listen to the user's topic while the context is open.

        Args:
            user_id (UUID): The connected user.

        Returns:
            AsyncIterator[LiveSubscription]: The subscription, released on exit.

        Raises:
            TooManyConnections: The user already holds ``max_per_user`` sockets here.
        """

        if self._open.get(user_id, 0) >= self.max_per_user:
            raise TooManyConnections
        self._open[user_id] = self._open.get(user_id, 0) + 1
        try:
            async with self.channel.subscribe(user_topic(user_id)) as subscription:
                yield subscription
        finally:
            remaining = self._open.get(user_id, 1) - 1
            if remaining > 0:
                self._open[user_id] = remaining
            else:
                self._open.pop(user_id, None)


def _kind(events: dict[UUID, dict[str, Any]]) -> str:
    return str(next(iter(events.values())).get("type"))


__all__ = ["NotificationLive", "TooManyConnections", "user_topic"]
