"""Contracts the notifications use cases need from the outside."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.notifications.domain.entities import (
    FeedItem,
    Notification,
    Person,
    PushSubscription,
    Recipient,
    Routing,
    Source,
    Status,
)


class NotificationRepository(Protocol):
    """Notifications, their recipients and the push subscriptions."""

    async def find_by_key(
        self, source: str, source_id: str, idempotency_key: str
    ) -> Notification | None:
        """The notification already ingested with this key."""

    async def create(self, notification: Notification) -> Notification:
        """Insert a notification; ``ConflictError`` when the key already exists."""

    async def add_recipients(self, notification_id: UUID, employee_ids: list[UUID]) -> int:
        """Give the notification to these employees; returns how many were new."""

    async def recipients(self, notification_id: UUID) -> list[UUID]:
        """Employees who received a notification."""

    async def due(self, now: datetime, limit: int) -> list[Notification]:
        """Scheduled notifications whose time has come, oldest first."""

    async def claim(self, notification_id: UUID, now: datetime) -> bool:
        """Mark a scheduled notification as sent; ``False`` when someone else did."""

    async def set_status(
        self, notification_id: UUID, status: Status, reason: str | None = None
    ) -> None:
        """Change the status of a notification."""

    async def add_user_recipients(self, notification_id: UUID, recipients: list[Recipient]) -> int:
        """Give the notification to these platform users; returns how many were new."""

    async def feed(
        self,
        person: Person,
        sources: tuple[Source, ...] | None,
        unread_only: bool,
        offset: int,
        limit: int,
    ) -> tuple[list[FeedItem], int, int]:
        """A page of a person's notifications (not dismissed), the total and the unread count."""

    async def unread_by_source(self, person: Person) -> dict[Source, int]:
        """How many open notifications a person has not read, per source."""

    async def mark_read(
        self,
        person: Person,
        notification_id: UUID | None,
        sources: tuple[Source, ...] | None,
        now: datetime,
    ) -> None:
        """Mark one notification (or all with ``None``) as read for a person."""

    async def dismiss(
        self,
        person: Person,
        notification_id: UUID | None,
        sources: tuple[Source, ...] | None,
        now: datetime,
        include_unread: bool = False,
    ) -> int:
        """Take one notification (or, with ``None``, every read one; with ``include_unread``,
        every one) out of a person's bell."""

    async def purge(
        self, read_before: datetime, orphaned_before: datetime
    ) -> tuple[int, list[Notification]]:
        """Delete for good the removed rows, the ones read before ``read_before`` and the sent
        notifications left without recipients; returns rows and notifications deleted."""

    async def routing(self, type_key: str) -> Routing | None:
        """Where TI sends a type of notice; ``None`` when it kept the catalog default."""

    async def received(self, person: Person, notification_id: UUID) -> Notification | None:
        """The notification, when it is in the person's bell (not removed)."""

    async def save_subscription(
        self,
        employee_id: UUID,
        endpoint: str,
        p256dh: str,
        auth: str,
        expires_at: datetime | None,
        user_agent: str | None,
    ) -> None:
        """Register (or move to this person) a browser for push."""

    async def delete_subscription(self, employee_id: UUID, endpoint: str) -> None:
        """Forget a browser of a person."""

    async def subscriptions(self, employee_ids: list[UUID]) -> list[PushSubscription]:
        """The browsers of these employees."""

    async def drop_subscription(self, subscription_id: UUID) -> None:
        """Forget a browser the push service no longer knows (404, 410)."""


class Directory(Protocol):
    """Employees, from the directory module (implemented by ``DirectoryService``)."""

    async def employee_id_of(self, principal: Principal) -> UUID | None:
        """The caller's employee."""

    async def employees_of_users(self, user_ids: list[UUID]) -> dict[UUID, UUID]:
        """The employee of each platform user (users without one are left out)."""

    async def audience(self, kind: str, values: list[str]) -> list[UUID]:
        """Active employees of an audience."""

    async def audience_catalog(self) -> tuple[list[Any], list[tuple[str, int]]]:
        """Sites and departments with their sizes."""


class AreaAudience(Protocol):
    """The part of ``areas.application.dto.AreaAudience`` this module reads."""

    area_id: UUID
    slug: str
    members: list[tuple[UUID, str | None]]


class Areas(Protocol):
    """Who in an area may open a module (implemented by ``AreaService``)."""

    async def module_audience(self, slug: str, modules: Sequence[str]) -> AreaAudience | None:
        """Active people of the area who may read one of the modules, each with the first."""


class Storage(Protocol):
    """The private bucket, where a notice's attachment is kept."""

    async def put_object(self, key: str, body: bytes, content_type: str | None = None) -> None:
        """Store an object."""

    async def get_object(self, key: str) -> bytes:
        """Read an object."""

    async def delete_object(self, key: str) -> None:
        """Delete an object."""


class FileGuard(Protocol):
    """Turns away and cleans an attachment (type, size, antivirus)."""

    max_attachment_bytes: int

    def refuse(self, name: str, size: int, count: int, total: int) -> str | None:
        """Why a file is turned away before it is read, or ``None``."""

    async def clean(self, name: str, content: bytes) -> tuple[str, str, str, bytes]:
        """(name, extension, content type, bytes) ready to store."""


class LiveSubscription(Protocol):
    """Messages of one topic for one connection."""

    async def get(self) -> dict[str, Any]:
        """Wait for the next message of the topic."""


class LiveChannel(Protocol):
    """Cross-process topics (implemented by ``RealtimeBroker`` over Redis pub/sub)."""

    async def publish(self, topic: str, message: dict[str, Any]) -> None:
        """Send a message to every subscriber of the topic, in every process."""

    def subscribe(self, topic: str) -> AbstractAsyncContextManager[LiveSubscription]:
        """Receive the topic's messages while the context is open."""


class PushSender(Protocol):
    """Web Push to one browser."""

    @property
    def public_key(self) -> str | None:
        """VAPID public key, or ``None`` when push is off."""

    async def send(self, subscription: PushSubscription, payload: dict[str, Any]) -> int | None:
        """Send; returns the HTTP status on failure (``None`` when delivered)."""
