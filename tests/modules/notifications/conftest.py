"""In-memory adapters for the notifications tests."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.errors import ConflictError, InvalidInputError
from app.modules.notifications.application.live import NotificationLive
from app.modules.notifications.application.service import NotificationService
from app.modules.notifications.domain.entities import FeedItem, PushSubscription, Routing, Status
from tests.modules.costs.fakes import FakeGuard, FakeStorage

NOW = datetime(2026, 11, 4, 15, 0, tzinfo=UTC)


class FakeDirectory:
    def __init__(self) -> None:
        self.by_user: dict[uuid.UUID, uuid.UUID] = {}
        self.sites: dict[str, list[uuid.UUID]] = {}
        self.areas: dict[str, list[uuid.UUID]] = {}
        self.everyone: list[uuid.UUID] = []

    def employee(self, user_id=None, site=None, area=None) -> uuid.UUID:
        employee_id = uuid.uuid4()
        self.everyone.append(employee_id)
        if user_id is not None:
            self.by_user[user_id] = employee_id
        if site:
            self.sites.setdefault(site, []).append(employee_id)
        if area:
            self.areas.setdefault(area.lower(), []).append(employee_id)
        return employee_id

    async def employee_id_of(self, principal):
        return self.by_user.get(principal.user_id)

    async def employees_of_users(self, user_ids):
        return {u: self.by_user[u] for u in user_ids if u in self.by_user}

    async def audience(self, kind, values):
        if kind == "TODOS":
            return list(self.everyone)
        if kind == "SEDE":
            return [e for v in values for e in self.sites.get(v, [])]
        if kind == "AREA":
            return [e for v in values for e in self.areas.get(v.lower(), [])]
        if kind == "EMPLEADOS":
            try:
                ids = [uuid.UUID(v) for v in values]
            except ValueError as exc:
                raise InvalidInputError(
                    "audiencia.valores tiene identificadores inválidos"
                ) from exc
            return [e for e in ids if e in self.everyone]
        raise InvalidInputError(kind)

    async def audience_catalog(self):
        site = SimpleNamespace(id=uuid.uuid4(), name="Bodega", employee_count=2)
        return [site], [("BI", 3)]


class FakePush:
    def __init__(self, key: str | None = "public-key") -> None:
        self.key = key
        self.sent: list[tuple[str, dict]] = []
        self.answers: dict[str, int] = {}

    @property
    def public_key(self):
        return self.key

    async def send(self, subscription, payload):
        self.sent.append((subscription.endpoint, payload))
        return self.answers.get(subscription.endpoint)


@dataclass
class Row:
    notification_id: uuid.UUID
    employee_id: uuid.UUID | None
    user_id: uuid.UUID | None
    created_at: datetime
    area_id: uuid.UUID | None = None
    href: str | None = None
    read_at: datetime | None = None
    dismissed_at: datetime | None = None

    def of(self, person) -> bool:
        return (self.user_id is not None and self.user_id == person.user_id) or (
            person.employee_id is not None and self.employee_id == person.employee_id
        )


class FakeAreas:
    """``AreaService.module_audience``: area slug -> (area id, [(user, module or None)])."""

    def __init__(self) -> None:
        self.audiences: dict[str, tuple[uuid.UUID, list[tuple[uuid.UUID, str | None]]]] = {}
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def area(self, slug: str, *members: tuple[uuid.UUID, str | None]) -> uuid.UUID:
        area_id = uuid.uuid4()
        self.audiences[slug] = (area_id, list(members))
        return area_id

    async def module_audience(self, slug, modules):
        self.calls.append((slug, tuple(modules)))
        if slug not in self.audiences:
            return None
        area_id, members = self.audiences[slug]
        return SimpleNamespace(area_id=area_id, slug=slug, members=list(members))


class FakeRepository:
    def __init__(self) -> None:
        self.notifications: dict[uuid.UUID, object] = {}
        self.rows: list[Row] = []
        self.subs: dict[str, PushSubscription] = {}
        self.dropped: list[uuid.UUID] = []
        self.routes: dict[str, Routing] = {}

    def _received(self) -> datetime:
        return NOW.replace(microsecond=len(self.rows))

    def _open(self, person, sources):
        return [
            row
            for row in self.rows
            if row.of(person)
            and row.dismissed_at is None
            and (sources is None or self.notifications[row.notification_id].source in sources)
        ]

    async def find_by_key(self, source, source_id, idempotency_key):
        return next(
            (
                n
                for n in self.notifications.values()
                if (n.source.value, n.source_id, n.idempotency_key)
                == (source, source_id, idempotency_key)
            ),
            None,
        )

    async def create(self, notification):
        if await self.find_by_key(
            notification.source.value, notification.source_id, notification.idempotency_key
        ):
            raise ConflictError("La notificación ya existe")
        stored = replace(notification, created_at=NOW)
        self.notifications[stored.id] = stored
        return stored

    async def add_recipients(self, notification_id, employee_ids):
        added = 0
        for employee_id in employee_ids:
            if any(
                r.notification_id == notification_id and r.employee_id == employee_id
                for r in self.rows
            ):
                continue
            self.rows.append(Row(notification_id, employee_id, None, self._received()))
            added += 1
        return added

    async def add_user_recipients(self, notification_id, recipients):
        added = 0
        for r in recipients:
            if any(
                row.notification_id == notification_id
                and (
                    row.user_id == r.user_id
                    or (r.employee_id is not None and row.employee_id == r.employee_id)
                )
                for row in self.rows
            ):
                continue
            self.rows.append(
                Row(
                    notification_id,
                    r.employee_id,
                    r.user_id,
                    self._received(),
                    area_id=r.area_id,
                    href=r.href,
                )
            )
            added += 1
        return added

    async def recipients(self, notification_id):
        return [
            r.employee_id
            for r in self.rows
            if r.notification_id == notification_id and r.employee_id is not None
        ]

    async def due(self, now, limit):
        rows = [
            n
            for n in self.notifications.values()
            if n.status is Status.PROGRAMADA and n.scheduled_for <= now
        ]
        return sorted(rows, key=lambda n: n.scheduled_for)[:limit]

    async def claim(self, notification_id, now):
        current = self.notifications[notification_id]
        if current.status is not Status.PROGRAMADA:
            return False
        self.notifications[notification_id] = replace(current, status=Status.ENVIADA, sent_at=now)
        return True

    async def set_status(self, notification_id, status, reason=None):
        current = self.notifications[notification_id]
        self.notifications[notification_id] = replace(current, status=status, failure_reason=reason)

    async def feed(self, person, sources, unread_only, offset, limit):
        mine = self._open(person, sources)
        unread = sum(1 for row in mine if row.read_at is None)
        if unread_only:
            mine = [row for row in mine if row.read_at is None]
        mine.sort(key=lambda row: row.created_at, reverse=True)
        items = [
            FeedItem(
                self.notifications[row.notification_id],
                row.read_at is not None,
                row.created_at,
                row.href,
            )
            for row in mine[offset : offset + limit]
        ]
        return items, len(mine), unread

    async def mark_read(self, person, notification_id, sources, now):
        for row in self._open(person, sources):
            if row.read_at is None and notification_id in (None, row.notification_id):
                row.read_at = now

    async def purge(self, read_before, orphaned_before):
        kept = [
            row
            for row in self.rows
            if row.dismissed_at is None and (row.read_at is None or row.read_at >= read_before)
        ]
        removed = len(self.rows) - len(kept)
        self.rows = kept
        held = {row.notification_id for row in kept}
        orphans = [
            n
            for n in self.notifications.values()
            if n.status in (Status.ENVIADA, Status.CANCELADA)
            and n.created_at < orphaned_before
            and n.id not in held
        ]
        for notification in orphans:
            del self.notifications[notification.id]
        return removed, orphans

    async def dismiss(self, person, notification_id, sources, now, include_unread=False):
        removed = 0
        for row in self._open(person, sources):
            wanted = (
                (include_unread or row.read_at is not None)
                if notification_id is None
                else row.notification_id == notification_id
            )
            if wanted:
                row.dismissed_at = now
                removed += 1
        return removed

    async def routing(self, type_key):
        return self.routes.get(type_key)

    async def received(self, person, notification_id):
        mine = [row for row in self._open(person, None) if row.notification_id == notification_id]
        return self.notifications[notification_id] if mine else None

    async def unread_by_source(self, person):
        counts: dict = {}
        for row in self._open(person, None):
            if row.read_at is None:
                source = self.notifications[row.notification_id].source
                counts[source] = counts.get(source, 0) + 1
        return counts

    async def save_subscription(self, employee_id, endpoint, p256dh, auth, expires_at, user_agent):
        current = self.subs.get(endpoint)
        self.subs[endpoint] = PushSubscription(
            current.id if current else uuid.uuid4(), employee_id, endpoint, p256dh, auth
        )

    async def delete_subscription(self, employee_id, endpoint):
        sub = self.subs.get(endpoint)
        if sub and sub.employee_id == employee_id:
            del self.subs[endpoint]

    async def subscriptions(self, employee_ids):
        return [s for s in self.subs.values() if s.employee_id in employee_ids]

    async def drop_subscription(self, subscription_id):
        self.dropped.append(subscription_id)
        for endpoint, sub in list(self.subs.items()):
            if sub.id == subscription_id:
                del self.subs[endpoint]


class FakeSubscription:
    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()

    async def get(self):
        return await self.queue.get()


class FakeChannel:
    """Topics of a single process (the Redis broker's publish/subscribe)."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []
        self.subscribers: dict[str, list[FakeSubscription]] = {}
        self.failing: set[str] = set()

    async def publish(self, topic, message):
        if topic in self.failing:
            raise ConnectionError("redis down")
        self.published.append((topic, message))
        for subscription in self.subscribers.get(topic, []):
            subscription.queue.put_nowait(message)

    @contextlib.asynccontextmanager
    async def subscribe(self, topic):
        subscription = FakeSubscription()
        self.subscribers.setdefault(topic, []).append(subscription)
        try:
            yield subscription
        finally:
            self.subscribers[topic].remove(subscription)

    def to(self, user_id) -> list[dict]:
        return [m for t, m in self.published if t == f"notifications:user:{user_id}"]


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.repository = FakeRepository()
        self.push = FakePush()
        self.areas = FakeAreas()
        self.channel = FakeChannel()
        self.live = NotificationLive(self.channel, max_per_user=2)
        self.storage = FakeStorage()
        self.now = NOW
        self.service = NotificationService(
            self.repository,
            self.directory,
            self.push,
            self.areas,
            self.live,
            clock=lambda: self.now,
            storage=self.storage,
            guard=FakeGuard(),
        )


@pytest.fixture
def world() -> World:
    return World()
