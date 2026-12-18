"""Vista comercial (2026-12-18): BI and the platform administrators act as a salesperson, a
coordinator or a director of the commercial master, to see the commercial modules as that
person does and to work as them.

Rules:
- Who may: a platform owner or admin, or a member of BI (``bi``). Checked on every request: a
  person who loses it leaves the view on their next request.
- Whom: a person of the commercial master: an active salesperson (``consumo.vendedores``), a
  coordinator or a director (``consumo.supervisores``). Never another platform user as such.
- Under the view the person's permissions apply: their platform user's areas and roles when
  they have one (by e-mail), otherwise the role of Comercial named for their kind
  (Asesor comercial, Coordinador, Director). The platform role is dropped: an administrator is
  not one inside the view.
- Their customers apply: a salesperson's codes, a coordinator's teams, every customer for a
  director.
- What is done in the view is real (2026-12-18, "Real, sin marca"); every record keeps the real
  user as its author (``created_by`` and the like), and the bell stays the real user's.
- The view lasts until the person leaves it or for eight hours. Starting and leaving it go to
  the permissions log.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import (
    COORDINATOR_VIEW,
    DIRECTOR_VIEW,
    SELLER_VIEW,
    VIEW_KINDS,
    Principal,
    ViewSubject,
)
from app.modules.salespeople.domain.entities import RosterEntry, clean_code
from app.modules.salespeople.domain.ports import SalesRoster, UserLookup, ViewStore

logger = logging.getLogger(__name__)

VIEW_TTL_SECONDS = 8 * 3600
ROLE_NAMES: Mapping[str, str] = {
    SELLER_VIEW: "Asesor comercial",
    COORDINATOR_VIEW: "Coordinador",
    DIRECTOR_VIEW: "Director",
}
KIND_LABELS: Mapping[str, str] = {
    SELLER_VIEW: "Vendedor",
    COORDINATOR_VIEW: "Coordinador",
    DIRECTOR_VIEW: "Director",
}
MAX_PEOPLE = 50


@dataclass(frozen=True)
class ViewPerson:
    """A person of the commercial master BI may act as."""

    kind: str
    code: str
    name: str | None
    email: str | None
    team: str | None
    has_user: bool


@dataclass(frozen=True)
class ActiveView:
    """The view a person is in."""

    subject: ViewSubject
    started_at: datetime
    expires_at: datetime

    def as_json(self) -> str:
        return json.dumps(
            {
                "kind": self.subject.kind,
                "code": self.subject.code,
                "name": self.subject.name,
                "email": self.subject.email,
                "user_id": str(self.subject.user_id) if self.subject.user_id else None,
                "role_name": self.subject.role_name,
                "started_at": self.started_at.isoformat(),
                "expires_at": self.expires_at.isoformat(),
            }
        )

    @classmethod
    def from_json(cls, text: str) -> ActiveView:
        data = json.loads(text)
        return cls(
            subject=ViewSubject(
                kind=data["kind"],
                code=data["code"],
                name=data.get("name"),
                email=data.get("email"),
                user_id=UUID(data["user_id"]) if data.get("user_id") else None,
                role_name=data["role_name"],
            ),
            started_at=datetime.fromisoformat(data["started_at"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
        )


def _kind(kind: str) -> str:
    value = (kind or "").strip().lower()
    if value not in VIEW_KINDS:
        raise InvalidInputError("El tipo debe ser seller, coordinator o director")
    return value


class CommercialViewService:
    """Start, read, leave and apply the commercial view."""

    def __init__(
        self,
        store: ViewStore,
        roster: SalesRoster,
        users: UserLookup,
        access,
        allowed_area_slugs: tuple[str, ...] = ("bi",),
        ttl: int = VIEW_TTL_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            store (ViewStore): Where the active views live.
            roster (SalesRoster): The commercial master in the warehouse.
            users (UserLookup): Platform users (``active_emails``).
            access: ``AreaService``: ``profile(principal)`` and ``record_global_event``.
            allowed_area_slugs (tuple[str, ...]): Areas whose members may use the view.
            ttl (int): Seconds a view lasts.
            clock (Callable[[], datetime]): The current time.
        """

        self.store = store
        self.roster = roster
        self.users = users
        self.access = access
        self.allowed_area_slugs = allowed_area_slugs
        self.ttl = ttl
        self.clock = clock

    async def can_use(self, principal: Principal) -> bool:
        """Whether the real person may act as someone of the commercial master."""

        if principal.view is not None:
            return False
        if principal.is_platform_admin:
            return True
        profile = await self.access.profile(principal)
        return any(slug in profile.areas for slug in self.allowed_area_slugs)

    async def _require(self, principal: Principal) -> None:
        if not await self.can_use(principal):
            raise ForbiddenError(
                "Solo BI y los administradores de la plataforma usan la vista comercial"
            )

    async def _entries(self, kind: str) -> list[RosterEntry]:
        if kind == SELLER_VIEW:
            return [entry for entry in await self.roster.sellers() if entry.is_active]
        if kind == COORDINATOR_VIEW:
            return [entry for entry in await self.roster.supervisors() if entry.is_active]
        return await self.roster.directors()

    async def people(
        self, principal: Principal, kind: str, q: str | None = None, limit: int = MAX_PEOPLE
    ) -> list[ViewPerson]:
        """People of one kind to act as, filtered by part of the code, name, e-mail or team.

        Args:
            principal (Principal): The real person (BI or an administrator).
            kind (str): ``seller``, ``coordinator`` or ``director``.
            q (str | None): Text to look for.
            limit (int): At most this many.

        Returns:
            list[ViewPerson]: Sorted by name.
        """

        await self._require(principal)
        kind = _kind(kind)
        term = " ".join((q or "").lower().split())
        emails = await self.users.active_emails()
        found: list[ViewPerson] = []
        for entry in await self._entries(kind):
            text = " ".join(
                value.lower()
                for value in (entry.code, entry.name, entry.email, entry.team)
                if value
            )
            if term and term not in text:
                continue
            found.append(
                ViewPerson(
                    kind,
                    entry.code,
                    entry.name,
                    entry.email,
                    entry.team,
                    bool(entry.email and entry.email.lower() in emails),
                )
            )
        found.sort(key=lambda person: ((person.name or "").lower(), person.code))
        return found[:limit]

    async def start(self, principal: Principal, kind: str, code: str) -> ActiveView:
        """Act as a person of the commercial master.

        Args:
            principal (Principal): The real person.
            kind (str): ``seller``, ``coordinator`` or ``director``.
            code (str): Their code (salesperson code, or the master's ``nit``).

        Returns:
            ActiveView: The view, stored for eight hours.

        Raises:
            ForbiddenError: The person may not use the view.
            NotFoundError: Nobody of that kind has the code.
        """

        await self._require(principal)
        kind = _kind(kind)
        code = clean_code(code or "")
        entry = next((item for item in await self._entries(kind) if item.code == code), None)
        if entry is None:
            raise NotFoundError(
                f"No hay un {KIND_LABELS[kind].lower()} activo con el código {code}"
            )
        email = (entry.email or "").strip().lower() or None
        user_id = (await self.users.active_emails()).get(email) if email else None
        now = self.clock()
        view = ActiveView(
            ViewSubject(kind, entry.code, entry.name, email, user_id, ROLE_NAMES[kind]),
            now,
            now + timedelta(seconds=self.ttl),
        )
        await self.store.save(principal.user_id, view.as_json(), self.ttl)
        await self._event("commercial_view_started", principal, view.subject)
        return view

    async def stop(self, principal: Principal) -> None:
        """Leave the view (nothing happens outside one)."""

        current = await self._stored(principal.user_id)
        await self.store.delete(principal.user_id)
        if current is not None:
            await self._event("commercial_view_ended", principal, current.subject)

    async def current(self, principal: Principal) -> ActiveView | None:
        """The view the real person is in, while it lasts and they may use it."""

        view = await self._stored(principal.user_id)
        if view is None:
            return None
        if not await self.can_use(principal):
            await self.store.delete(principal.user_id)
            return None
        return view

    async def apply(self, principal: Principal) -> Principal:
        """The request's principal: the real person acting as the viewed one, or as is."""

        try:
            view = await self.current(principal)
        except Exception:  # noqa: BLE001 - without the store the person works as themselves
            logger.warning("commercial view: could not read the active view", exc_info=True)
            return principal
        return principal.viewing(view.subject) if view is not None else principal

    async def _stored(self, actor_id: UUID) -> ActiveView | None:
        text = await self.store.get(actor_id)
        if not text:
            return None
        try:
            view = ActiveView.from_json(text)
        except (ValueError, KeyError, TypeError):
            await self.store.delete(actor_id)
            return None
        if view.expires_at <= self.clock():
            await self.store.delete(actor_id)
            return None
        return view

    async def _event(self, action: str, principal: Principal, subject: ViewSubject) -> None:
        record = getattr(self.access, "record_global_event", None)
        if record is None:
            return
        try:
            await record(
                action,
                principal,
                target_user_id=subject.user_id,
                detail={"kind": subject.kind, "code": subject.code, "name": subject.name},
            )
        except Exception:  # noqa: BLE001 - the log never blocks the view
            logger.warning("commercial view: could not log %s", action, exc_info=True)


__all__ = [
    "KIND_LABELS",
    "ROLE_NAMES",
    "ActiveView",
    "CommercialViewService",
    "ViewPerson",
]
