"""Notifications: what Strapi publishes reaches each employee, and the platform's modules
tell the people of other areas what they did (an approved increase, a PQRSF case)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class Source(StrEnum):
    """What a notification is about (the intranet's values)."""

    NOTICIA = "NOTICIA"
    EVENTO = "EVENTO"
    CERTIFICADO = "CERTIFICADO"
    # Raised by the platform itself (never by Strapi): news on a PQRSF case.
    PQRSF = "PQRSF"
    # Raised by a module of the workspace through ``notify`` (a type of the catalog).
    PLATAFORMA = "PLATAFORMA"


class Scope(StrEnum):
    """Which bell a notification belongs to."""

    # The workspace's bell: what the modules raise.
    WORKSPACE = "workspace"
    # The general view's bell: what Strapi publishes.
    GENERAL = "general"


SCOPE_SOURCES: dict[Scope, tuple[Source, ...]] = {
    Scope.WORKSPACE: (Source.PLATAFORMA, Source.PQRSF),
    Scope.GENERAL: (Source.NOTICIA, Source.EVENTO, Source.CERTIFICADO),
}


class AudienceType(StrEnum):
    """Who receives a notification."""

    TODOS = "TODOS"
    SEDE = "SEDE"
    AREA = "AREA"
    EMPLEADOS = "EMPLEADOS"
    # Platform users, fixed when the notice is raised (``notify``, ``ring``).
    USUARIOS = "USUARIOS"


class Trigger(StrEnum):
    """Why a notification exists."""

    PUBLICACION = "PUBLICACION"
    PROGRAMADA = "PROGRAMADA"
    RECORDATORIO = "RECORDATORIO"


class Status(StrEnum):
    """Where a notification is in its life."""

    PROGRAMADA = "PROGRAMADA"
    ENVIADA = "ENVIADA"
    CANCELADA = "CANCELADA"


@dataclass
class Notification:
    """One notice sent (or to send) to an audience."""

    id: UUID
    source: Source
    source_id: str
    title: str
    idempotency_key: str
    audience_type: AudienceType
    status: Status
    trigger: Trigger
    source_slug: str | None = None
    summary: str | None = None
    audience_values: list[str] = field(default_factory=list)
    scheduled_for: datetime | None = None
    sent_at: datetime | None = None
    created_by: str | None = None
    failure_reason: str | None = None
    created_at: datetime | None = None
    # A platform notice: its type of the catalog, its values and who raised it.
    type_key: str | None = None
    data: dict[str, Any] | None = None
    actor_user_id: UUID | None = None

    @property
    def href(self) -> str:
        """Where the notification takes the person in the general view."""

        return href_for(self.source, self.source_slug)


@dataclass(frozen=True)
class FeedItem:
    """A notification as one person sees it."""

    notification: Notification
    read: bool
    received_at: datetime
    # A platform notice opens a page of the area it reached the person through.
    recipient_href: str | None = None

    @property
    def href(self) -> str:
        """Where the notification takes this person."""

        return self.recipient_href or self.notification.href


@dataclass(frozen=True)
class Person:
    """Whose bell: a platform user, and their employee when the directory has one.

    Strapi's notices reach the employee; the platform's, the user. A bell shows both.
    """

    user_id: UUID
    employee_id: UUID | None = None


@dataclass(frozen=True)
class Recipient:
    """A platform user who receives a notice, through one area and to one page."""

    user_id: UUID
    employee_id: UUID | None = None
    area_id: UUID | None = None
    href: str | None = None


@dataclass(frozen=True)
class Routing:
    """Where a type of notice goes, as TI configured it."""

    is_enabled: bool
    area_slugs: tuple[str, ...]


@dataclass(frozen=True)
class NotifyResult:
    """What ``notify`` did."""

    id: UUID | None
    duplicate: bool
    recipients: int
    area_slugs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Feed:
    """A page of a person's notifications."""

    items: list[FeedItem]
    total: int
    page: int
    page_size: int
    unread: int


@dataclass(frozen=True)
class IngestCommand:
    """What Strapi sends when something is published (the intranet's contract)."""

    source: Source
    source_id: str
    title: str
    idempotency_key: str
    audience_type: AudienceType
    audience_values: list[str] = field(default_factory=list)
    slug: str | None = None
    summary: str | None = None
    scheduled_for: datetime | None = None
    reminder_days_before: int | None = None
    event_date: date | None = None
    published_by: str | None = None


@dataclass(frozen=True)
class IngestResult:
    """What the ingestion did."""

    id: UUID
    status: Status
    duplicate: bool
    recipients: int | None
    reminder_id: UUID | None


@dataclass(frozen=True)
class PushSubscription:
    """A browser that receives Web Push for one employee."""

    id: UUID
    employee_id: UUID
    endpoint: str
    p256dh: str
    auth: str


def href_for(source: Source, slug: str | None) -> str:
    """The page of the general view a notification opens.

    Args:
        source (Source): What it is about.
        slug (str | None): Strapi slug of the news or event.

    Returns:
        str: A path of the UI.
    """

    if source is Source.NOTICIA:
        return f"/noticias/{slug}" if slug else "/noticias"
    if source is Source.EVENTO:
        return f"/eventos/{slug}" if slug else "/eventos"
    if source in (Source.PQRSF, Source.PLATAFORMA):
        # The slug is the path of the page in the UI.
        return slug or "/"
    return "/perfil"
