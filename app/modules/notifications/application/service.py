"""Use cases of the notifications: the bell, read marks, Web Push, Strapi's ingestion and
the notices the platform's modules raise.

Rules of Strapi's publications (the intranet's, kept as they were):
- Strapi sends one ingestion per publication. The key ``(source, source_id,
  idempotency_key)`` makes a retry harmless; republishing with a new key notifies again.
- Without ``programadaPara`` the notification goes out at once: recipients are fixed then
  (the audience as it is now) and push leaves right after. With it, the dispatch loop
  sends it when its time comes; more than 24 hours late it is cancelled, never sent late.
- An event with ``recordatorioDiasAntes`` also schedules a reminder at 08:00 (local time)
  that many days before ``fechaEvento``, unless that moment already passed.
- They reach employees: a person without one (a guest, the dev user) does not get them.

Rules of the platform's notices (``notify``, ``ring``):
- They reach platform users, with or without an employee; recipients are fixed when the
  notice is raised. ``notify`` takes its areas from TI's routing (or the type's default)
  and, in each, the active people who may read one of the type's modules; a person in two
  areas gets it once, through the first; whoever raised it does not get it.
- The key makes a repeated call harmless.

How long a notice stays (2026-12-14, both bells): an unread one, until the person reads or
removes it; a read one, 30 days. Removing one, every read one or the whole bell hides it at
once; the daily job ``notifications-purge`` (00:25) deletes for good the removed and expired
rows, and the notices nobody keeps any more with their attachment.

TI's test notices (``send_test``, temporary, 2026-12-14): an administrator sends a message,
with an optional attachment, to every active person of one area (and to themselves if they
ask), to see the bells, the live channel and push work. They are ``PLATAFORMA`` notices of
type ``ti.prueba``, outside the catalog and TI's routing.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.notifications.application.live import NotificationLive
from app.modules.notifications.domain.catalog import path_for, require_type
from app.modules.notifications.domain.entities import (
    SCOPE_SOURCES,
    AudienceType,
    Feed,
    IngestCommand,
    IngestResult,
    Notification,
    NotifyResult,
    Person,
    Recipient,
    Scope,
    Source,
    Status,
    Trigger,
)
from app.modules.notifications.domain.ports import (
    Areas,
    Directory,
    FileGuard,
    NotificationRepository,
    PushSender,
    Storage,
)

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 50
LATE_LIMIT = timedelta(hours=24)
DISPATCH_BATCH = 50
PUSH_BATCH = 25
REMINDER_HOUR = time(8, 0)
TEST_TYPE = "ti.prueba"
# A read notice leaves the bell this long after it was read (2026-12-14); an unread one stays.
READ_RETENTION = timedelta(days=30)
# A notice without recipients this old is deleted; younger, its recipients may be on the way.
ORPHAN_GRACE = timedelta(days=1)


@dataclass(frozen=True)
class Upload:
    """A file as it arrived, before the guard cleans it."""

    filename: str
    content: bytes


@dataclass(frozen=True)
class Attachment:
    """A notice's attachment, ready to download."""

    name: str
    content_type: str
    content: bytes


def attachment_key(notification_id: UUID) -> str:
    """Where a notice's attachment lives in the bucket."""

    return f"notificaciones/{notification_id}/adjunto"


def item_json(
    notification: Notification, href: str | None, read: bool, received_at: datetime
) -> dict[str, Any]:
    """A notification as the bell shows it (the feed and the live channel share it).

    Args:
        notification (Notification): The notification.
        href (str | None): The page it opens for this person; ``None``, the notification's.
        read (bool): Whether the person read it.
        received_at (datetime): When it reached the person.

    Returns:
        dict[str, Any]: The intranet's fields.
    """

    return {
        "id": str(notification.id),
        "titulo": notification.title,
        "resumen": notification.summary,
        "href": href or notification.href,
        "fuente": notification.source.value,
        "tipo": notification.type_key,
        "datos": notification.data,
        "leida": read,
        "creada_en": received_at.isoformat(),
    }


class NotificationService:
    """The bells, the ingestion from Strapi and the notices of the platform's modules."""

    def __init__(
        self,
        repository: NotificationRepository,
        directory: Directory,
        push: PushSender,
        areas: Areas | None = None,
        live: NotificationLive | None = None,
        timezone: str = "America/Bogota",
        clock: Callable[[], datetime] | None = None,
        storage: Storage | None = None,
        guard: FileGuard | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (NotificationRepository): Notifications and subscriptions.
            directory (Directory): Employees and audiences.
            push (PushSender): Web Push.
            areas (Areas | None): Who in an area may open a module (for ``notify``).
            live (NotificationLive | None): Tells the open sockets; ``None``, nobody.
            timezone (str): Zone of the reminders' 08:00.
            clock (Callable[[], datetime] | None): Current instant, for tests.
            storage (Storage | None): The bucket of the attachments; ``None``, none.
            guard (FileGuard | None): Type, size and antivirus of an attachment.
        """

        self.repository = repository
        self.directory = directory
        self.push = push
        self.areas = areas
        self.live = live
        self.storage = storage
        self.guard = guard
        self.zone = ZoneInfo(timezone)
        self.clock = clock or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------------ the bell

    async def _person(self, principal: Principal) -> Person:
        return Person(principal.user_id, await self.directory.employee_id_of(principal))

    async def feed(
        self,
        principal: Principal,
        page: int = 1,
        page_size: int = 10,
        unread_only: bool = False,
        scope: Scope | None = None,
    ) -> Feed:
        """A page of the caller's notifications, newest first, without the removed ones.

        Args:
            principal (Principal): The caller.
            page (int): From 1.
            page_size (int): 1 to ``MAX_PAGE_SIZE``.
            unread_only (bool): Only the unread ones.
            scope (Scope | None): Only one bell's (workspace or general); ``None``, both.

        Returns:
            Feed: The page, the total and how many are unread.
        """

        if page < 1 or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página desde 1 y tamaño entre 1 y {MAX_PAGE_SIZE}")
        items, total, unread = await self.repository.feed(
            await self._person(principal),
            SCOPE_SOURCES[scope] if scope else None,
            unread_only,
            (page - 1) * page_size,
            page_size,
        )
        return Feed(items, total, page, page_size, unread)

    async def unread_count(self, principal: Principal, scope: Scope | None = None) -> int:
        """How many notifications the caller has not read.

        Args:
            principal (Principal): The caller.
            scope (Scope | None): Only one bell's; ``None``, both.

        Returns:
            int: The count.
        """

        return (await self.feed(principal, 1, 1, scope=scope)).unread

    async def unread_counts(self, principal: Principal) -> dict[Scope, int]:
        """How many notifications the caller has not read, per bell, in one query.

        Args:
            principal (Principal): The caller.

        Returns:
            dict[Scope, int]: Unread count of each bell.
        """

        by_source = await self.repository.unread_by_source(await self._person(principal))
        return {
            scope: sum(by_source.get(source, 0) for source in sources)
            for scope, sources in SCOPE_SOURCES.items()
        }

    async def mark_read(
        self, principal: Principal, notification_id: UUID | None, scope: Scope | None = None
    ) -> None:
        """Mark one notification, or all of them, as read for the caller (and their tabs).

        Args:
            principal (Principal): The caller.
            notification_id (UUID | None): The notification; ``None`` for all.
            scope (Scope | None): With ``None`` as the notification, only one bell's.
        """

        await self.repository.mark_read(
            await self._person(principal),
            notification_id,
            SCOPE_SOURCES[scope] if scope else None,
            self.clock(),
        )
        await self._tell_tabs(principal, "notification.read", notification_id, scope)

    async def _tell_tabs(
        self,
        principal: Principal,
        kind: str,
        notification_id: UUID | None,
        scope: Scope | None,
        every: bool = False,
    ) -> None:
        """Keep the caller's other tabs in step with a change made in one."""

        if self.live is not None:
            event: dict[str, Any] = {
                "type": kind,
                "id": str(notification_id) if notification_id else None,
                "ambito": scope.value if scope else None,
            }
            if every:
                # The whole bell was emptied, the unread ones too.
                event["todas"] = True
            await self.live.publish([principal.user_id], event)

    async def dismiss(
        self,
        principal: Principal,
        notification_id: UUID | None,
        scope: Scope | None = None,
        include_unread: bool = False,
    ) -> int:
        """Remove one notification, every read one, or (``include_unread``) every one from
        the caller's bell. It is never shown again; the daily purge deletes it for good.

        Args:
            principal (Principal): The caller.
            notification_id (UUID | None): The notification; ``None`` for every read one.
            scope (Scope | None): Only one bell's; ``None``, both.
            include_unread (bool): With ``None`` as the notification, empty the bell.

        Returns:
            int: How many were removed (0 when it was not the caller's).
        """

        removed = await self.repository.dismiss(
            await self._person(principal),
            notification_id,
            SCOPE_SOURCES[scope] if scope else None,
            self.clock(),
            include_unread,
        )
        if removed:
            await self._tell_tabs(
                principal,
                "notification.dismissed",
                notification_id,
                scope,
                every=notification_id is None and include_unread,
            )
        return removed

    async def purge(self) -> dict[str, Any]:
        """Delete for good what left the bells (job ``notifications-purge``, daily).

        A notice the person removed, one read over ``READ_RETENTION`` ago, and a sent notice
        nobody keeps any more, with its attachment. An unread notice stays until it is read
        or removed.

        Returns:
            dict[str, Any]: Rows, notifications and attachments deleted.
        """

        now = self.clock()
        rows, notifications = await self.repository.purge(now - READ_RETENTION, now - ORPHAN_GRACE)
        attachments = 0
        for notification in notifications:
            if not (notification.data or {}).get("adjunto") or self.storage is None:
                continue
            try:
                await self.storage.delete_object(attachment_key(notification.id))
                attachments += 1
            except Exception:
                logger.warning(
                    "Could not delete the attachment of notification %s",
                    notification.id,
                    exc_info=True,
                )
        return {
            "destinatarios": rows,
            "notificaciones": len(notifications),
            "adjuntos": attachments,
        }

    # ------------------------------------------------------------------ push

    def public_key(self) -> str | None:
        """VAPID public key the browser subscribes with, or ``None`` when push is off."""

        return self.push.public_key

    async def subscribe(
        self,
        principal: Principal,
        endpoint: str,
        p256dh: str,
        auth: str,
        expires_at: datetime | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Register the caller's browser for push.

        Args:
            principal (Principal): The caller.
            endpoint (str): Push service URL of the browser.
            p256dh (str): Browser public key.
            auth (str): Browser auth secret.
            expires_at (datetime | None): When the browser drops the subscription.
            user_agent (str | None): The browser, for support.
        """

        if not endpoint.startswith("https://"):
            raise InvalidInputError("El endpoint de push debe ser https")
        employee_id = await self.directory.employee_id_of(principal)
        if employee_id is not None:
            await self.repository.save_subscription(
                employee_id, endpoint, p256dh, auth, expires_at, (user_agent or "")[:300] or None
            )

    async def unsubscribe(self, principal: Principal, endpoint: str) -> None:
        """Forget one of the caller's browsers.

        Args:
            principal (Principal): The caller.
            endpoint (str): Push service URL of the browser.
        """

        employee_id = await self.directory.employee_id_of(principal)
        if employee_id is not None:
            await self.repository.delete_subscription(employee_id, endpoint)

    # ------------------------------------------------------------------ ingestion

    async def ingest(self, command: IngestCommand) -> IngestResult:
        """Turn a Strapi publication into a notification (and maybe a reminder).

        Args:
            command (IngestCommand): What was published, for whom and when.

        Returns:
            IngestResult: The notification, whether it was a retry, its recipients.

        Raises:
            InvalidInputError: Missing audience values, a reminder outside an event, or
                a schedule in the past.
        """

        self._validate(command)
        existing = await self.repository.find_by_key(
            command.source.value, command.source_id, command.idempotency_key
        )
        if existing is not None:
            return IngestResult(existing.id, existing.status, True, None, None)
        recipients = None
        if command.audience_type is not AudienceType.TODOS:
            # Fails before creating anything when the audience has bad identifiers.
            await self.directory.audience(command.audience_type.value, command.audience_values)
        now = self.clock()
        immediate = command.scheduled_for is None
        notification = Notification(
            id=uuid.uuid4(),
            source=command.source,
            source_id=command.source_id,
            source_slug=command.slug,
            title=command.title,
            summary=command.summary,
            idempotency_key=command.idempotency_key,
            audience_type=command.audience_type,
            audience_values=list(command.audience_values),
            trigger=Trigger.PUBLICACION if immediate else Trigger.PROGRAMADA,
            status=Status.ENVIADA if immediate else Status.PROGRAMADA,
            scheduled_for=command.scheduled_for,
            sent_at=now if immediate else None,
            created_by=f"strapi:{command.published_by}" if command.published_by else None,
        )
        try:
            notification = await self.repository.create(notification)
        except ConflictError:
            # A concurrent retry won the race: answer with the one it created.
            winner = await self.repository.find_by_key(
                command.source.value, command.source_id, command.idempotency_key
            )
            if winner is None:
                raise
            return IngestResult(winner.id, winner.status, True, None, None)
        if immediate:
            recipients = await self._deliver(notification)
        reminder = await self._reminder(command, now)
        return IngestResult(notification.id, notification.status, False, recipients, reminder)

    async def audiences(self) -> dict[str, Any]:
        """Sites and areas Strapi's editors can aim at, with their sizes.

        Returns:
            dict[str, Any]: ``sedes`` and ``areas``.
        """

        sites, departments = await self.directory.audience_catalog()
        return {
            "sedes": [
                {"id": str(s.id), "nombre": s.name, "empleados": s.employee_count} for s in sites
            ],
            "areas": [{"nombre": name, "empleados": count} for name, count in departments],
        }

    # ------------------------------------------------------------------ platform notices

    async def ring(
        self, user_ids: list[UUID], key: str, title: str, summary: str, path: str
    ) -> None:
        """Put a notice from a platform module in these users' bells, with Web Push.

        Used by PQRSF and the action plans for news on a case: the module already knows
        who to tell. The key makes a repeated call harmless.

        Args:
            user_ids (list[UUID]): Platform users to tell.
            key (str): Idempotency key of this notice.
            title (str): Headline (up to 200 characters).
            summary (str): One line (up to 500 characters).
            path (str): UI path the notice opens.
        """

        users = list(dict.fromkeys(user_ids))
        if not users:
            return
        notification = self._platform_notice(
            Source.PQRSF, path[:255], key, title, summary, path[:255], [str(u) for u in users]
        )
        await self._send_to_users(notification, {user: (None, None) for user in users})

    async def notify(
        self,
        type_key: str,
        *,
        key: str,
        title: str,
        summary: str | None = None,
        params: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        actor: Principal | None = None,
        only: Sequence[UUID] | None = None,
    ) -> NotifyResult:
        """Tell the areas TI routes this type to what a module just did.

        Call it after the business action is stored, and never let its failure undo it.

        Args:
            type_key (str): A type of ``domain.catalog``.
            key (str): Idempotency key of this notice (e.g. ``alza:{id}:aprobada``).
            title (str): Headline (up to 200 characters).
            summary (str | None): One line (up to 500 characters).
            params (Mapping[str, Any] | None): Values of the type's link paths.
            data (Mapping[str, Any] | None): Values the UI may show with the notice.
            actor (Principal | None): Who did it; they are not told.
            only (Sequence[UUID] | None): Just these people (the ones who asked for it).
                The areas say which page each one opens; one found in none of them is
                told without a page.

        Returns:
            NotifyResult: The notification (``None`` when nobody had to receive it),
                whether it was a repeat, how many received it and through which areas.

        Raises:
            InvalidInputError: An unknown type, or a link that needs a missing param.
        """

        kind = require_type(type_key)
        if self.areas is None:
            raise RuntimeError("NotificationService.notify needs the areas port")
        routing = await self.repository.routing(type_key)
        if routing is not None and not routing.is_enabled:
            return NotifyResult(None, False, 0)
        slugs = routing.area_slugs if routing is not None else kind.default_area_slugs
        params = dict(params or {})
        recipients: dict[UUID, tuple[UUID | None, str | None]] = {}
        reached: list[str] = []
        for slug in slugs:
            audience = await self.areas.module_audience(slug, kind.modules)
            if audience is None:
                logger.warning("Notice %s routed to a missing area %s", type_key, slug)
                continue
            for user_id, module in audience.members:
                if user_id in recipients or (actor is not None and user_id == actor.user_id):
                    continue
                if only is not None and user_id not in only:
                    continue
                recipients[user_id] = (
                    audience.area_id,
                    path_for(kind, module, audience.slug, params),
                )
                if audience.slug not in reached:
                    reached.append(audience.slug)
        for user_id in only or ():
            if actor is None or user_id != actor.user_id:
                recipients.setdefault(user_id, (None, None))
        if not recipients:
            return NotifyResult(None, False, 0)
        notification = self._platform_notice(
            Source.PLATAFORMA, type_key, key, title, summary, None, list(reached)
        )
        notification.type_key = type_key
        notification.data = dict(data) if data else None
        notification.actor_user_id = actor.user_id if actor else None
        if actor is not None:
            notification.created_by = actor.email
        return await self._send_to_users(notification, recipients, tuple(reached))

    # ------------------------------------------------------------------ TI's test notices

    async def send_test(
        self,
        principal: Principal,
        area_slug: str,
        title: str,
        message: str,
        upload: Upload | None = None,
        include_me: bool = True,
    ) -> NotifyResult:
        """Send a test notice to every active person of an area (temporary, TI only).

        Args:
            principal (Principal): The caller; a platform administrator.
            area_slug (str): The area whose people receive it.
            title (str): Headline (up to 200 characters).
            message (str): The message (up to 500 characters).
            upload (Upload | None): An optional attachment (PDF, picture, Excel or Word).
            include_me (bool): The caller receives it too, member of the area or not.

        Returns:
            NotifyResult: The notification and how many received it.

        Raises:
            ForbiddenError: The caller is not an administrator.
            NotFoundError: No such area.
            InvalidInputError: Nobody to send it to, or an attachment that cannot be kept.
        """

        if not principal.is_platform_admin:
            raise ForbiddenError("Solo un administrador de TI envía notificaciones de prueba")
        if self.areas is None:
            raise RuntimeError("NotificationService.send_test needs the areas port")
        title, message = title.strip(), message.strip()
        if not title or not message:
            raise InvalidInputError("Escribe el título y el mensaje")
        audience = await self.areas.module_audience(area_slug, ())
        if audience is None:
            raise NotFoundError(f"El área {area_slug} no existe")
        href = f"/{audience.slug}"
        recipients: dict[UUID, tuple[UUID | None, str | None]] = {
            user_id: (audience.area_id, href) for user_id, _ in audience.members
        }
        if include_me:
            recipients.setdefault(principal.user_id, (None, href))
        if not recipients:
            raise InvalidInputError("El área no tiene personas activas a quién enviarla")
        notification = self._platform_notice(
            Source.PLATAFORMA,
            TEST_TYPE,
            f"prueba:{uuid.uuid4()}",
            title,
            message,
            None,
            [audience.slug],
        )
        notification.type_key = TEST_TYPE
        notification.actor_user_id = principal.user_id
        notification.created_by = principal.email
        data: dict[str, Any] = {"prueba": True, "area": audience.slug}
        if upload is not None and upload.content:
            data["adjunto"] = await self._store_attachment(notification.id, upload)
        notification.data = data
        return await self._send_to_users(notification, recipients, (audience.slug,))

    async def _store_attachment(self, notification_id: UUID, upload: Upload) -> dict[str, Any]:
        """Clean the attachment and keep it in the bucket; returns what the bell shows."""

        if self.storage is None or self.guard is None:
            raise InvalidInputError("Los adjuntos de las notificaciones no están habilitados")
        reason = self.guard.refuse(upload.filename, len(upload.content), 0, 0)
        if reason:
            raise InvalidInputError(f"El adjunto no se puede enviar: {reason}")
        name, _, content_type, content = await self.guard.clean(upload.filename, upload.content)
        await self.storage.put_object(attachment_key(notification_id), content, content_type)
        return {"nombre": name, "tipo": content_type, "tamano": len(content)}

    async def attachment(self, principal: Principal, notification_id: UUID) -> Attachment:
        """The attachment of a notice in the caller's bell.

        Raises:
            NotFoundError: The notice is not the caller's, or it has no attachment.
        """

        notification = await self.repository.received(
            await self._person(principal), notification_id
        )
        meta = (notification.data or {}).get("adjunto") if notification else None
        if notification is None or not isinstance(meta, dict) or self.storage is None:
            raise NotFoundError("La notificación no tiene adjunto")
        content = await self.storage.get_object(attachment_key(notification.id))
        return Attachment(
            str(meta.get("nombre") or "adjunto"),
            str(meta.get("tipo") or "application/octet-stream"),
            content,
        )

    def _platform_notice(
        self,
        source: Source,
        source_id: str,
        key: str,
        title: str,
        summary: str | None,
        slug: str | None,
        audience: list[str],
    ) -> Notification:
        return Notification(
            id=uuid.uuid4(),
            source=source,
            source_id=source_id,
            source_slug=slug,
            title=title[:200],
            summary=summary[:500] if summary else None,
            idempotency_key=key[:255],
            audience_type=AudienceType.USUARIOS,
            audience_values=audience,
            trigger=Trigger.PUBLICACION,
            status=Status.ENVIADA,
            sent_at=self.clock(),
        )

    async def _send_to_users(
        self,
        notification: Notification,
        recipients: Mapping[UUID, tuple[UUID | None, str | None]],
        area_slugs: tuple[str, ...] = (),
    ) -> NotifyResult:
        """Store a platform notice with its recipients (user -> area, page) and push it."""

        existing = await self.repository.find_by_key(
            notification.source.value, notification.source_id, notification.idempotency_key
        )
        if existing is not None:
            return NotifyResult(existing.id, True, 0, area_slugs)
        try:
            notification = await self.repository.create(notification)
        except ConflictError:
            winner = await self.repository.find_by_key(
                notification.source.value, notification.source_id, notification.idempotency_key
            )
            if winner is None:
                raise
            return NotifyResult(winner.id, True, 0, area_slugs)
        employees = await self.directory.employees_of_users(list(recipients))
        rows = [
            Recipient(user_id, employees.get(user_id), area_id, href)
            for user_id, (area_id, href) in recipients.items()
        ]
        added = await self.repository.add_user_recipients(notification.id, rows)
        if self.live is not None:
            # After the rows are stored: a client that refetches on this event finds them.
            await self.live.publish_each(
                {
                    row.user_id: {
                        "type": "notification.created",
                        "notification": item_json(
                            notification, row.href, False, notification.sent_at or self.clock()
                        ),
                    }
                    for row in rows
                }
            )
        try:
            await self._push(
                notification,
                [row.employee_id for row in rows if row.employee_id is not None],
                {row.employee_id: row.href for row in rows if row.employee_id and row.href},
            )
        except Exception:
            logger.warning("Push of notification %s failed", notification.id, exc_info=True)
        return NotifyResult(notification.id, False, added, area_slugs)

    # ------------------------------------------------------------------ dispatch

    async def dispatch_due(self) -> tuple[int, int]:
        """Send the scheduled notifications whose time has come.

        Returns:
            tuple[int, int]: How many were sent and how many were cancelled (too late).
        """

        now = self.clock()
        sent = cancelled = 0
        for notification in await self.repository.due(now, DISPATCH_BATCH):
            if notification.scheduled_for and now - notification.scheduled_for > LATE_LIMIT:
                await self.repository.set_status(
                    notification.id, Status.CANCELADA, "Vencida: más de 24 h de retraso"
                )
                cancelled += 1
                continue
            if not await self.repository.claim(notification.id, now):
                continue
            await self._deliver(notification)
            sent += 1
        return sent, cancelled

    async def _deliver(self, notification: Notification) -> int:
        employees = await self.directory.audience(
            notification.audience_type.value, notification.audience_values
        )
        added = await self.repository.add_recipients(notification.id, employees)
        try:
            await self._push(notification, employees)
        except Exception:
            # Push is a courtesy: the bell already has the notification.
            logger.warning("Push of notification %s failed", notification.id, exc_info=True)
        return added

    async def _push(
        self,
        notification: Notification,
        employees: list[UUID],
        hrefs: Mapping[UUID, str] | None = None,
    ) -> None:
        if self.push.public_key is None or not employees:
            return
        subscriptions = await self.repository.subscriptions(employees)
        payload = {
            "id": str(notification.id),
            "titulo": notification.title,
            "cuerpo": (notification.summary or "")[:120],
            "href": notification.href,
            "icono": "/icons/jdh-192.png",
        }
        hrefs = hrefs or {}

        def payload_for(employee_id: UUID) -> dict[str, Any]:
            href = hrefs.get(employee_id)
            return {**payload, "href": href} if href else payload

        for start in range(0, len(subscriptions), PUSH_BATCH):
            batch = subscriptions[start : start + PUSH_BATCH]
            statuses = await asyncio.gather(
                *(self.push.send(sub, payload_for(sub.employee_id)) for sub in batch)
            )
            for subscription, status in zip(batch, statuses, strict=True):
                if status in (404, 410):
                    await self.repository.drop_subscription(subscription.id)

    async def _reminder(self, command: IngestCommand, now: datetime) -> UUID | None:
        if command.reminder_days_before is None or command.event_date is None:
            return None
        day = command.event_date - timedelta(days=command.reminder_days_before)
        moment = datetime.combine(day, REMINDER_HOUR, tzinfo=self.zone).astimezone(UTC)
        if moment <= now:
            return None
        key = f"{command.idempotency_key}:recordatorio"
        existing = await self.repository.find_by_key(command.source.value, command.source_id, key)
        if existing is not None:
            return existing.id
        reminder = await self.repository.create(
            Notification(
                id=uuid.uuid4(),
                source=command.source,
                source_id=command.source_id,
                source_slug=command.slug,
                title=command.title,
                summary=command.summary,
                idempotency_key=key,
                audience_type=command.audience_type,
                audience_values=list(command.audience_values),
                trigger=Trigger.RECORDATORIO,
                status=Status.PROGRAMADA,
                scheduled_for=moment,
                created_by=f"strapi:{command.published_by}" if command.published_by else None,
            )
        )
        return reminder.id

    def _validate(self, command: IngestCommand) -> None:
        if command.audience_type is not AudienceType.TODOS and not command.audience_values:
            raise InvalidInputError(
                f"audiencia.valores es requerido cuando audiencia.tipo = "
                f"{command.audience_type.value}"
            )
        if command.reminder_days_before is not None:
            if command.source is not Source.EVENTO:
                raise InvalidInputError("recordatorioDiasAntes solo aplica cuando fuente = EVENTO")
            if command.event_date is None:
                raise InvalidInputError("fechaEvento es requerido con recordatorioDiasAntes")
        if command.scheduled_for is not None and command.scheduled_for <= self.clock():
            raise InvalidInputError("programadaPara debe ser una fecha futura")
