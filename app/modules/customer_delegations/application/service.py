"""Delegación de clientes: who covers whom (2026-12-21).

Rules:

- ``read`` (module ``delegacion-clientes``): the classifications, the classified people, their
  delegations, the salespeople search and the log. ``manage``: everything that changes them.
- Who manages without configuring anything: the platform administrators, the leader and the
  responsible of an area where the module is on (BI and Comercial by default), and whoever
  holds ``comercial-director`` by name in Comercial (its directors).
- Classifying someone never gives them the quoter: they need ``cotizador`` or
  ``actualizacion-listas`` from an area role (``has_quoter_access`` and ``sin_cotizador``).
- A classification's level never changes once created; deactivating it stops it from giving
  access and from being assigned.
- A classification ``all`` is refused (422) to whoever already sees every customer by their
  role or area, and to a coordinator with a team.
- Delegations need a classification in force (any level), a last day and an active
  salesperson; the same salesperson twice on overlapping days, or the person's own code, is a
  conflict (409).
- Every change goes to the permissions log with before and after.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, Protocol
from uuid import UUID

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.customer_delegations.application.levels import in_force_level
from app.modules.customer_delegations.domain.entities import (
    ACCESS_LEVELS,
    ALL,
    CLASSIFICATION_CREATED,
    CLASSIFICATION_UPDATED,
    CLASSIFIED_STATUSES,
    DELEGATION_IN_FORCE,
    EVENT_ACTIONS,
    EVERY,
    IN_FORCE,
    MAX_SELLERS_PER_REQUEST,
    SCHEDULED,
    SELLER_DELEGATED,
    SELLER_DELEGATION_CHANGED,
    SELLER_DELEGATION_ENDED,
    USER_CLASSIFICATION_ENDED,
    USER_CLASSIFIED,
    Classification,
    ClassifiedUser,
    SellerDelegation,
    classification_key,
)
from app.modules.customer_delegations.domain.ports import DelegationRepository
from app.modules.identity.domain.principal import DirectoryUser, Principal
from app.modules.salespeople.domain.entities import ALL as SCOPE_ALL
from app.modules.salespeople.domain.entities import TEAM, RosterEntry

SIN_COTIZADOR = "sin_cotizador"


class _Policy(Protocol):
    async def is_manager(self, principal: Principal) -> bool: ...


class _ReadPolicy(_Policy, Protocol):
    async def can_read(self, principal: Principal) -> bool: ...


class _Users(Protocol):
    async def require_user(self, email: str) -> DirectoryUser: ...

    async def get_users(self, user_ids) -> dict[UUID, DirectoryUser]: ...

    async def active_admin_ids(self) -> list[UUID]: ...


class _Roster(Protocol):
    async def sellers(self) -> list[RosterEntry]: ...

    async def supervisors(self) -> list[RosterEntry]: ...


class _Scopes(Protocol):
    async def scope_for(self, principal: Principal): ...


class _Audit(Protocol):
    async def record_global_event(
        self, action: str, principal: Principal | None, *, target_user_id, detail=None
    ) -> None: ...

    async def module_events(
        self,
        actions: Sequence[str],
        *,
        target_user_id: UUID | None,
        offset: int,
        limit: int,
    ) -> tuple[list, int]: ...


class _Calendar(Protocol):
    def today(self) -> date: ...


@dataclass(frozen=True)
class DelegationView:
    """A delegation with its salesperson and the names of who made and ended it."""

    delegation: SellerDelegation
    seller_name: str
    seller_team: str | None
    status: str
    created_by_name: str
    ended_by_name: str | None


@dataclass(frozen=True)
class ClassifiedView:
    """A classified person as the module lists them."""

    classified: ClassifiedUser
    user: DirectoryUser
    classification: Classification
    status: str
    active_sellers: tuple[DelegationView, ...]
    has_quoter_access: bool
    warnings: tuple[str, ...]
    created_by_name: str


@dataclass(frozen=True)
class DelegatedSellerView:
    code: str
    name: str
    valid_from: date
    valid_until: date


@dataclass(frozen=True)
class MyDelegationView:
    """The caller's classification in force and their delegated salespeople."""

    classification: Classification | None
    valid_until: date | None
    sellers: tuple[DelegatedSellerView, ...]


@dataclass(frozen=True)
class SellerOptionView:
    code: str
    name: str
    team: str | None
    coordinator_name: str | None
    # (who has it delegated, until when).
    delegates: tuple[tuple[str, date], ...]


@dataclass(frozen=True)
class EventView:
    at: datetime
    by_name: str
    action: str
    user_name: str
    detail: dict[str, Any]


@dataclass(frozen=True)
class Page[T]:
    items: tuple[T, ...]
    total: int
    page: int
    size: int


def _name(user: DirectoryUser | None) -> str:
    if user is None:
        return ""
    return user.display_name or user.email or ""


def _clean(text: str | None) -> str | None:
    value = (text or "").strip()
    return value or None


def _page_of(rows: Sequence, page: int, size: int) -> tuple[Sequence, int]:
    if page < 1 or not 1 <= size <= 200:
        raise InvalidInputError("Página o tamaño inválido")
    start = (page - 1) * size
    return rows[start : start + size], len(rows)


# The log's ``detail`` (the UI builds each line from these keys): the state after the change
# (or before it, when it ends) at the top, plus ``before`` and ``after``.


def _classification_detail(item: Classification) -> dict[str, Any]:
    return {
        "classification_name": item.name,
        "description": item.description,
        "access_level": item.access_level,
        "is_active": item.is_active,
    }


def _classified_detail(item: ClassifiedUser, classification: Classification) -> dict[str, Any]:
    return {
        "classification_name": classification.name,
        "access_level": classification.access_level,
        "valid_from": item.valid_from.isoformat(),
        "valid_until": item.valid_until.isoformat() if item.valid_until else None,
        "note": item.note,
    }


def _delegation_detail(item: SellerDelegation, seller_name: str) -> dict[str, Any]:
    return {
        "seller_code": item.seller_code,
        "seller_name": seller_name,
        "valid_from": item.valid_from.isoformat(),
        "valid_until": item.valid_until.isoformat(),
        "reason": item.reason,
    }


def _flat(detail: dict[str, Any]) -> dict[str, Any]:
    """The detail with the state after the change (or before, when it ends) at the top."""

    state = detail.get("after") or detail.get("before") or {}
    return {**state, **detail}


class CustomerDelegationService:
    """Classifications, classified people and delegated salespeople."""

    def __init__(
        self,
        repository: DelegationRepository,
        users: _Users,
        roster: _Roster,
        scopes: _Scopes,
        access: _ReadPolicy,
        directors: _Policy | None,
        quoter: _Policy,
        audit: _Audit,
        calendar: _Calendar,
    ) -> None:
        """Create the service.

        Args:
            repository (DelegationRepository): The module's tables.
            users (_Users): Platform users.
            roster (_Roster): The sales force in the warehouse.
            scopes (_Scopes): The plain sales scope (``SalesScopeService``), to refuse a
                classification ``all`` to whoever already sees every customer or leads a team.
            access (_ReadPolicy): ``read`` and ``manage`` on ``delegacion-clientes``.
            directors (_Policy | None): Comercial's directors (``comercial-director`` by
                name): they manage the module too.
            quoter (_Policy): Whether a person quotes or updates lists (``manage`` on
                ``cotizador`` or ``actualizacion-listas``).
            audit (_Audit): The permissions log.
            calendar (_Calendar): Bogotá's today.
        """

        self.repository = repository
        self.users = users
        self.roster = roster
        self.scopes = scopes
        self.access = access
        self.directors = directors
        self.quoter = quoter
        self.audit = audit
        self.calendar = calendar

    # ------------------------------------------------------------ access

    async def can_manage(self, principal: Principal) -> bool:
        """Whether the caller changes classifications and delegations."""

        if await self.access.is_manager(principal):
            return True
        return self.directors is not None and await self.directors.is_manager(principal)

    async def can_read(self, principal: Principal) -> bool:
        """Whether the caller reads the module."""

        return await self.access.can_read(principal) or await self.can_manage(principal)

    async def permissions(self, principal: Principal) -> tuple[bool, bool]:
        """``(can_read, can_manage)`` of the caller.

        Args:
            principal (Principal): The caller.

        Returns:
            tuple[bool, bool]: Read and manage.
        """

        manage = await self.can_manage(principal)
        return manage or await self.access.can_read(principal), manage

    async def _require_read(self, principal: Principal) -> None:
        if not await self.can_read(principal):
            raise ForbiddenError("No tienes permiso para consultar la delegación de clientes")

    async def _require_manage(self, principal: Principal) -> None:
        if not await self.can_manage(principal):
            raise ForbiddenError("No tienes permiso para gestionar la delegación de clientes")

    async def _event(
        self, action: str, principal: Principal, user_id: UUID | None, detail: dict[str, Any]
    ) -> None:
        await self.audit.record_global_event(
            action, principal, target_user_id=user_id, detail=_flat(detail)
        )

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    async def _roster(self) -> dict[str, RosterEntry]:
        return {entry.code: entry for entry in await self.roster.sellers()}

    async def _seller_name(self, code: str) -> str:
        """A salesperson's name for the log (the code when the warehouse does not answer)."""

        try:
            entry = (await self._roster()).get(code)
        except Exception:  # noqa: BLE001 - the name is a convenience
            entry = None
        return entry.name if entry and entry.name else code

    async def _classification(self, classification_id: UUID) -> Classification:
        found = await self.repository.get_classification(classification_id)
        if found is None:
            raise NotFoundError("Clasificación no encontrada")
        return found

    async def _target(self, user: DirectoryUser) -> Principal:
        """The person as the platform would see them signing in (for their scope and their
        permissions)."""

        admins = set(await self.users.active_admin_ids())
        is_admin = user.id in admins
        return Principal(
            user_id=user.id,
            email=user.email or "",
            display_name=user.display_name,
            is_platform_admin=is_admin,
            role="admin" if is_admin else "user",
        )

    async def _user(self, user_id: UUID) -> DirectoryUser:
        found = (await self.users.get_users([user_id])).get(user_id)
        if found is None:
            raise NotFoundError("Usuario no encontrado")
        return found

    @staticmethod
    def _check_dates(start: date, end: date | None) -> None:
        if end is not None and end < start:
            raise InvalidInputError("La fecha final no puede ser anterior a la inicial")

    async def _check_level(self, user: DirectoryUser, classification: Classification) -> None:
        """A classification ``all`` adds nothing to whoever already sees every customer, and
        would take a coordinator's team view away."""

        if classification.access_level != ALL:
            return
        scope = await self.scopes.scope_for(await self._target(user))
        who = _name(user)
        if scope.scope == SCOPE_ALL:
            raise InvalidInputError(
                f"{who} ya ve todos los clientes por su rol o su área: la clasificación "
                f"«{classification.name}» no le agrega nada"
            )
        if scope.scope == TEAM:
            raise InvalidInputError(
                f"{who} es coordinador con equipo: no se le puede dar la clasificación "
                f"«{classification.name}», que ve todos los clientes"
            )

    async def _delegation_views(
        self, rows: Sequence[SellerDelegation], today: date
    ) -> list[DelegationView]:
        if not rows:
            return []
        roster = await self._roster()
        people = await self.users.get_users(
            {row.created_by_id for row in rows if row.created_by_id}
            | {row.ended_by_id for row in rows if row.ended_by_id}
        )
        views = []
        for row in rows:
            entry = roster.get(row.seller_code)
            views.append(
                DelegationView(
                    delegation=row,
                    seller_name=(entry.name if entry and entry.name else row.seller_code),
                    seller_team=entry.team if entry else None,
                    status=row.status(today),
                    created_by_name=_name(people.get(row.created_by_id))
                    if row.created_by_id
                    else "",
                    ended_by_name=_name(people.get(row.ended_by_id)) if row.ended_by_id else None,
                )
            )
        return views

    async def _classified_view(
        self,
        item: ClassifiedUser,
        today: date,
        *,
        users: dict[UUID, DirectoryUser] | None = None,
        classifications: dict[UUID, Classification] | None = None,
        delegations: Sequence[SellerDelegation] | None = None,
    ) -> ClassifiedView:
        if users is None:
            users = await self.users.get_users(
                {item.user_id} | ({item.created_by_id} if item.created_by_id else set())
            )
        user = users.get(item.user_id) or DirectoryUser(item.user_id, None, None, False)
        classification = (classifications or {}).get(
            item.classification_id
        ) or await self._classification(item.classification_id)
        if delegations is None:
            delegations = await self.repository.delegations([item.user_id], include_ended=False)
        active = [
            row
            for row in delegations
            if row.user_id == item.user_id and row.status(today) == DELEGATION_IN_FORCE
        ]
        quotes = await self.quoter.is_manager(await self._target(user))
        return ClassifiedView(
            classified=item,
            user=user,
            classification=classification,
            status=item.status(today),
            active_sellers=tuple(await self._delegation_views(active, today)),
            has_quoter_access=quotes,
            warnings=() if quotes else (SIN_COTIZADOR,),
            created_by_name=_name(users.get(item.created_by_id)) if item.created_by_id else "",
        )

    # ------------------------------------------------------------ the caller

    async def my_delegation(self, principal: Principal) -> MyDelegationView:
        """The caller's classification in force and their delegated salespeople, in force or
        scheduled. Nothing under a commercial view: the delegations are the real user's.

        Args:
            principal (Principal): The caller.

        Returns:
            MyDelegationView: Their classification and salespeople.
        """

        empty = MyDelegationView(None, None, ())
        if principal.view is not None:
            return empty
        today = self.calendar.today()
        level, classification = await in_force_level(self.repository, principal.user_id, today)
        if level is None:
            return empty
        classified = await self.repository.open_classification(principal.user_id)
        rows = [
            row
            for row in await self.repository.delegations([principal.user_id], include_ended=False)
            if row.status(today) in (DELEGATION_IN_FORCE, SCHEDULED)
        ]
        names = {code: entry.name for code, entry in (await self._roster()).items()}
        sellers = tuple(
            DelegatedSellerView(
                row.seller_code,
                names.get(row.seller_code) or row.seller_code,
                row.valid_from,
                row.valid_until,
            )
            for row in sorted(rows, key=lambda row: (row.valid_from, row.seller_code))
        )
        return MyDelegationView(
            classification,  # type: ignore[arg-type]
            classified.valid_until if classified else None,
            sellers,
        )

    # ------------------------------------------------------------ classifications

    async def classifications(
        self, principal: Principal, include_inactive: bool = False
    ) -> list[Classification]:
        """The catalog by name, each with its people in force.

        Args:
            principal (Principal): A reader.
            include_inactive (bool): Also the deactivated ones.

        Returns:
            list[Classification]: The classifications.
        """

        await self._require_read(principal)
        return await self.repository.list_classifications(include_inactive, self.calendar.today())

    async def create_classification(
        self, principal: Principal, name: str, description: str | None, access_level: str
    ) -> Classification:
        """Add a classification to the catalog.

        Args:
            principal (Principal): A manager.
            name (str): Its name (unique).
            description (str | None): What it is for.
            access_level (str): ``all`` or ``assigned``; never changes later.

        Returns:
            Classification: The new classification.

        Raises:
            ConflictError: Another one has the name.
        """

        await self._require_manage(principal)
        name = (name or "").strip()
        if not name:
            raise InvalidInputError("Escribe el nombre de la clasificación")
        if access_level not in ACCESS_LEVELS:
            raise InvalidInputError("El nivel debe ser all o assigned")
        key = classification_key(name)
        if not key:
            raise InvalidInputError("El nombre debe tener letras o números")
        if await self.repository.classification_taken(name, key):
            raise ConflictError(f"Ya existe una clasificación llamada «{name}»")
        created = await self.repository.create_classification(
            key=key,
            name=name,
            description=_clean(description),
            access_level=access_level,
            actor_id=principal.user_id,
        )
        await self._event(
            CLASSIFICATION_CREATED,
            principal,
            None,
            {
                "classification_id": str(created.id),
                "before": None,
                "after": _classification_detail(created),
            },
        )
        return created

    async def update_classification(
        self,
        principal: Principal,
        classification_id: UUID,
        *,
        name: str | None = None,
        description: str | None = None,
        description_set: bool = False,
        is_active: bool | None = None,
        access_level: str | None = None,
    ) -> Classification:
        """Rename, describe, deactivate or reactivate a classification.

        Args:
            principal (Principal): A manager.
            classification_id (UUID): The classification.
            name (str | None): New name.
            description (str | None): New description (with ``description_set``).
            description_set (bool): Whether the description was sent (``null`` clears it).
            is_active (bool | None): New state.
            access_level (str | None): Refused when it differs: the level never changes.

        Returns:
            Classification: The classification after the change.

        Raises:
            ConflictError: The level changes, or another one has the name.
        """

        await self._require_manage(principal)
        current = await self._classification(classification_id)
        if access_level is not None and access_level != current.access_level:
            raise ConflictError(
                "El nivel de una clasificación no cambia después de creada: crea otra"
            )
        new_name = current.name if name is None else name.strip()
        if not new_name:
            raise InvalidInputError("Escribe el nombre de la clasificación")
        if new_name != current.name and await self.repository.classification_taken(
            new_name, None, exclude_id=classification_id
        ):
            raise ConflictError(f"Ya existe una clasificación llamada «{new_name}»")
        updated = await self.repository.update_classification(
            classification_id,
            name=new_name,
            description=_clean(description) if description_set else current.description,
            is_active=current.is_active if is_active is None else is_active,
            actor_id=principal.user_id,
        )
        await self._event(
            CLASSIFICATION_UPDATED,
            principal,
            None,
            {
                "classification_id": str(classification_id),
                "before": _classification_detail(current),
                "after": _classification_detail(updated),
            },
        )
        # The store's single read does not count: the people in force come from the catalog.
        counted = await self.repository.list_classifications(True, self.calendar.today())
        count = next((item.user_count for item in counted if item.id == updated.id), 0)
        return replace(updated, user_count=count)

    # ------------------------------------------------------------ classified people

    async def classified_users(
        self,
        principal: Principal,
        *,
        classification_id: UUID | None = None,
        q: str | None = None,
        status: str = IN_FORCE,
        page: int = 1,
        size: int = 50,
    ) -> Page[ClassifiedView]:
        """The classified people, newest first.

        Args:
            principal (Principal): A reader.
            classification_id (UUID | None): Only this classification.
            q (str | None): Part of the person's name or e-mail, or of the code or name of a
                salesperson delegated to them.
            status (str): ``vigente``, ``vencido`` or ``todos``.
            page (int): 1-based page.
            size (int): 1 to 200 rows.

        Returns:
            Page[ClassifiedView]: The page.
        """

        await self._require_read(principal)
        if status not in (*CLASSIFIED_STATUSES, EVERY):
            raise InvalidInputError("El estado debe ser vigente, vencido o todos")
        today = self.calendar.today()
        rows = [
            row
            for row in await self.repository.classified()
            if (classification_id is None or row.classification_id == classification_id)
            and (status == EVERY or row.status(today) == status)
        ]
        users = await self.users.get_users(
            {row.user_id for row in rows} | {row.created_by_id for row in rows if row.created_by_id}
        )
        delegations = await self.repository.delegations(
            {row.user_id for row in rows}, include_ended=False
        )
        term = (q or "").strip().lower()
        if term:
            roster = await self._roster()

            def matches(row: ClassifiedUser) -> bool:
                user = users.get(row.user_id)
                texts = [user.email if user else None, user.display_name if user else None]
                for item in delegations:
                    if item.user_id == row.user_id and item.status(today) == DELEGATION_IN_FORCE:
                        entry = roster.get(item.seller_code)
                        texts += [item.seller_code, entry.name if entry else None]
                return any(term in (text or "").lower() for text in texts)

            rows = [row for row in rows if matches(row)]
        chunk, total = _page_of(rows, page, size)
        classifications = {
            item.id: item for item in await self.repository.list_classifications(True, today)
        }
        items = [
            await self._classified_view(
                row,
                today,
                users=users,
                classifications=classifications,
                delegations=delegations,
            )
            for row in chunk
        ]
        return Page(tuple(items), total, page, size)

    async def classify(
        self,
        principal: Principal,
        email: str,
        classification_id: UUID,
        valid_from: date,
        valid_until: date | None,
        note: str | None,
    ) -> ClassifiedView:
        """Classify a person chosen by their corporate e-mail (``POST /users``).

        Raises:
            NotFoundError: Nobody has the e-mail, or no such classification.
            ConflictError: The person is inactive, already has a classification in force
                (it is changed with ``PUT``), or the classification is inactive.
            InvalidInputError: The dates, or a classification ``all`` that adds nothing.
        """

        await self._require_manage(principal)
        user = await self.users.require_user(email)
        current = await self.repository.open_classification(user.id)
        today = self.calendar.today()
        if current is not None and current.status(today) == IN_FORCE:
            raise ConflictError(
                f"{_name(user)} ya tiene una clasificación vigente: cámbiala desde su fila"
            )
        classification, valid_from, valid_until = await self._check_classify(
            user, classification_id, valid_from, valid_until
        )
        if current is not None:
            # An open one that ran out: closed first, so the person has one open at most.
            await self.repository.end_classified(
                current.id, at=self._now(), actor_id=principal.user_id
            )
        created = await self.repository.create_classified(
            user_id=user.id,
            classification_id=classification.id,
            valid_from=valid_from,
            valid_until=valid_until,
            note=_clean(note),
            actor_id=principal.user_id,
        )
        await self._event(
            USER_CLASSIFIED,
            principal,
            user.id,
            {"before": None, "after": _classified_detail(created, classification)},
        )
        return await self._classified_view(created, today)

    async def reclassify(
        self,
        principal: Principal,
        user_id: UUID,
        classification_id: UUID,
        valid_from: date,
        valid_until: date | None,
        note: str | None,
    ) -> ClassifiedView:
        """Change the classification of a person already classified (``PUT /users/{id}``).

        Raises:
            NotFoundError: No such person, or no classification in force.
            ConflictError: The person is inactive, or the classification is inactive.
            InvalidInputError: The dates, or a classification ``all`` that adds nothing.
        """

        await self._require_manage(principal)
        user = await self._user(user_id)
        today = self.calendar.today()
        current = await self.repository.open_classification(user.id)
        if current is None or current.status(today) != IN_FORCE:
            raise NotFoundError(f"{_name(user)} no tiene una clasificación vigente")
        before = await self._classification(current.classification_id)
        classification, valid_from, valid_until = await self._check_classify(
            user, classification_id, valid_from, valid_until
        )
        updated = await self.repository.update_classified(
            current.id,
            classification_id=classification.id,
            valid_from=valid_from,
            valid_until=valid_until,
            note=_clean(note),
        )
        await self._event(
            USER_CLASSIFIED,
            principal,
            user.id,
            {
                "before": _classified_detail(current, before),
                "after": _classified_detail(updated, classification),
            },
        )
        return await self._classified_view(updated, today)

    async def _check_classify(
        self,
        user: DirectoryUser,
        classification_id: UUID,
        valid_from: date,
        valid_until: date | None,
    ) -> tuple[Classification, date, date | None]:
        if not user.is_active:
            raise ConflictError(f"{_name(user)} está inactivo: no se puede clasificar")
        classification = await self._classification(classification_id)
        if not classification.is_active:
            raise ConflictError(f"La clasificación «{classification.name}» está desactivada")
        self._check_dates(valid_from, valid_until)
        await self._check_level(user, classification)
        return classification, valid_from, valid_until

    async def unclassify(self, principal: Principal, user_id: UUID) -> None:
        """Close the person's classification and end every open delegation of theirs.

        Raises:
            NotFoundError: The person has no open classification.
        """

        await self._require_manage(principal)
        current = await self.repository.open_classification(user_id)
        if current is None:
            raise NotFoundError("La persona no está clasificada")
        classification = await self._classification(current.classification_id)
        now = self._now()
        await self.repository.end_classified(current.id, at=now, actor_id=principal.user_id)
        open_rows = await self.repository.delegations([user_id], include_ended=False)
        ended = await self.repository.end_delegations(
            [row.id for row in open_rows], at=now, actor_id=principal.user_id
        )
        await self._event(
            USER_CLASSIFICATION_ENDED,
            principal,
            user_id,
            {
                "before": _classified_detail(current, classification),
                "after": None,
                "ended_delegations": [row.seller_code for row in ended],
            },
        )
        for row in ended:
            await self._event(
                SELLER_DELEGATION_ENDED,
                principal,
                user_id,
                {
                    "delegation_id": str(row.id),
                    "before": _delegation_detail(row, await self._seller_name(row.seller_code)),
                    "after": None,
                },
            )

    # ------------------------------------------------------------ delegations

    async def user_delegations(
        self, principal: Principal, user_id: UUID, include_ended: bool = False
    ) -> list[DelegationView]:
        """A person's delegations, newest first.

        Args:
            principal (Principal): A reader.
            user_id (UUID): The person.
            include_ended (bool): Also the ended and expired ones.

        Returns:
            list[DelegationView]: The delegations.
        """

        await self._require_read(principal)
        today = self.calendar.today()
        rows = await self.repository.delegations([user_id], include_ended=include_ended)
        if not include_ended:
            rows = [row for row in rows if row.status(today) in (DELEGATION_IN_FORCE, SCHEDULED)]
        return await self._delegation_views(rows, today)

    async def delegate(
        self,
        principal: Principal,
        user_id: UUID,
        seller_codes: Sequence[str],
        valid_from: date,
        valid_until: date,
        reason: str | None,
    ) -> list[DelegationView]:
        """Delegate salespeople to a classified person.

        Raises:
            NotFoundError: No such person, or a code that is not an active salesperson.
            InvalidInputError: No classification in force, the dates, or no code.
            ConflictError: The person is inactive, already has that salesperson on days that
                overlap, or the code is their own.
        """

        await self._require_manage(principal)
        user = await self._user(user_id)
        if not user.is_active:
            raise ConflictError(f"{_name(user)} está inactivo: no se le delegan vendedores")
        today = self.calendar.today()
        current = await self.repository.open_classification(user_id)
        if current is None or current.status(today) != IN_FORCE:
            raise InvalidInputError(
                f"{_name(user)} no tiene una clasificación vigente: clasifícala primero"
            )
        codes = list(dict.fromkeys(code.strip() for code in seller_codes if code and code.strip()))
        if not codes:
            raise InvalidInputError("Elige al menos un vendedor")
        if len(codes) > MAX_SELLERS_PER_REQUEST:
            raise InvalidInputError(
                f"Se delegan como máximo {MAX_SELLERS_PER_REQUEST} vendedores a la vez"
            )
        self._check_dates(valid_from, valid_until)
        if valid_until < today:
            raise InvalidInputError("La fecha final ya pasó")
        roster = await self._roster()
        for code in codes:
            entry = roster.get(code)
            if entry is None or not entry.is_active:
                raise NotFoundError(f"No hay un vendedor activo con el código {code}")
        own = await self._own_codes(user, roster)
        mine = sorted(set(codes) & own)
        if mine:
            raise ConflictError(
                f"El vendedor {', '.join(mine)} es de {_name(user)}: no se le delega su "
                "propio código"
            )
        existing = await self.repository.delegations([user_id], include_ended=False)
        clash = sorted(
            {
                row.seller_code
                for row in existing
                if row.seller_code in codes and row.overlaps(valid_from, valid_until)
            }
        )
        if clash:
            raise ConflictError(
                f"{_name(user)} ya tiene al vendedor {', '.join(clash)} en fechas que se cruzan"
            )
        created = await self.repository.create_delegations(
            user_id,
            codes,
            valid_from=valid_from,
            valid_until=valid_until,
            reason=_clean(reason),
            actor_id=principal.user_id,
        )
        for row in created:
            await self._event(
                SELLER_DELEGATED,
                principal,
                user_id,
                {
                    "delegation_id": str(row.id),
                    "before": None,
                    "after": _delegation_detail(row, await self._seller_name(row.seller_code)),
                },
            )
        return await self._delegation_views(created, today)

    async def _own_codes(self, user: DirectoryUser, roster: dict[str, RosterEntry]) -> set[str]:
        """The person's own seller codes: their links, and the ones of their e-mail."""

        scope = await self.scopes.scope_for(await self._target(user))
        email = (user.email or "").strip().lower()
        by_email = {
            code
            for code, entry in roster.items()
            if email and (entry.email or "").strip().lower() == email
        }
        return set(scope.seller_codes) | by_email

    async def change_delegation(
        self,
        principal: Principal,
        delegation_id: UUID,
        *,
        valid_until: date | None = None,
        reason: str | None = None,
        reason_set: bool = False,
    ) -> DelegationView:
        """Extend or shorten a delegation, or change its reason.

        Raises:
            NotFoundError: No such delegation.
            ConflictError: It already ended, or the new days overlap another delegation of
                the same salesperson to the person.
            InvalidInputError: The last day before the first.
        """

        await self._require_manage(principal)
        current = await self.repository.get_delegation(delegation_id)
        if current is None:
            raise NotFoundError("Delegación no encontrada")
        if current.ended_at is not None:
            raise ConflictError("La delegación ya terminó: asigna el vendedor de nuevo")
        end = current.valid_until if valid_until is None else valid_until
        self._check_dates(current.valid_from, end)
        others = await self.repository.delegations([current.user_id], include_ended=False)
        if any(
            row.id != current.id
            and row.seller_code == current.seller_code
            and row.overlaps(current.valid_from, end)
            for row in others
        ):
            raise ConflictError(
                f"La persona ya tiene al vendedor {current.seller_code} en fechas que se cruzan"
            )
        updated = await self.repository.update_delegation(
            delegation_id,
            valid_until=end,
            reason=_clean(reason) if reason_set else current.reason,
        )
        name = await self._seller_name(current.seller_code)
        await self._event(
            SELLER_DELEGATION_CHANGED,
            principal,
            current.user_id,
            {
                "delegation_id": str(delegation_id),
                "before": _delegation_detail(current, name),
                "after": _delegation_detail(updated, name),
            },
        )
        return (await self._delegation_views([updated], self.calendar.today()))[0]

    async def end_delegation(self, principal: Principal, delegation_id: UUID) -> None:
        """End a delegation now: the person stops seeing the salesperson's customers.

        Raises:
            NotFoundError: No such delegation.
            ConflictError: It already ended.
        """

        await self._require_manage(principal)
        current = await self.repository.get_delegation(delegation_id)
        if current is None:
            raise NotFoundError("Delegación no encontrada")
        if current.ended_at is not None:
            raise ConflictError("La delegación ya terminó")
        await self.repository.end_delegations(
            [delegation_id], at=self._now(), actor_id=principal.user_id
        )
        await self._event(
            SELLER_DELEGATION_ENDED,
            principal,
            current.user_id,
            {
                "delegation_id": str(delegation_id),
                "before": _delegation_detail(current, await self._seller_name(current.seller_code)),
                "after": None,
            },
        )

    # ------------------------------------------------------------ sellers and log

    async def sellers(
        self, principal: Principal, q: str | None = None, page: int = 1, size: int = 50
    ) -> Page[SellerOptionView]:
        """Active salespeople by code, name or team, with who has each one delegated.

        Args:
            principal (Principal): A reader.
            q (str | None): Part of the code, the name or the team.
            page (int): 1-based page.
            size (int): 1 to 200 rows.

        Returns:
            Page[SellerOptionView]: The page.
        """

        await self._require_read(principal)
        today = self.calendar.today()
        entries = [entry for entry in await self.roster.sellers() if entry.is_active]
        term = (q or "").strip().lower()
        if term:
            entries = [
                entry
                for entry in entries
                if any(
                    term in (value or "").lower() for value in (entry.code, entry.name, entry.team)
                )
            ]
        entries.sort(key=lambda entry: ((entry.name or entry.code).casefold(), entry.code))
        chunk, total = _page_of(entries, page, size)
        coordinators = {entry.code: entry.name for entry in await self.roster.supervisors()}
        rows = [
            row
            for row in await self.repository.delegations_of_codes([e.code for e in chunk])
            if row.status(today) in (DELEGATION_IN_FORCE, SCHEDULED)
        ]
        people = await self.users.get_users({row.user_id for row in rows})
        items = tuple(
            SellerOptionView(
                code=entry.code,
                name=entry.name or entry.code,
                team=entry.team,
                coordinator_name=coordinators.get(entry.supervisor_code or ""),
                delegates=tuple(
                    (_name(people.get(row.user_id)), row.valid_until)
                    for row in sorted(rows, key=lambda row: row.valid_until)
                    if row.seller_code == entry.code
                ),
            )
            for entry in chunk
        )
        return Page(items, total, page, size)

    async def history(
        self, principal: Principal, user_id: UUID | None = None, page: int = 1, size: int = 50
    ) -> Page[EventView]:
        """The module's log, newest first.

        Args:
            principal (Principal): A reader.
            user_id (UUID | None): Only the changes of this person.
            page (int): 1-based page.
            size (int): 1 to 100 rows.

        Returns:
            Page[EventView]: The page.
        """

        await self._require_read(principal)
        if page < 1 or not 1 <= size <= 100:
            raise InvalidInputError("Página o tamaño inválido")
        events, total = await self.audit.module_events(
            EVENT_ACTIONS, target_user_id=user_id, offset=(page - 1) * size, limit=size
        )
        people = await self.users.get_users(
            {event.actor_user_id for event in events if event.actor_user_id}
            | {event.target_user_id for event in events if event.target_user_id}
        )
        items = tuple(
            EventView(
                at=event.at,
                by_name=_name(people.get(event.actor_user_id)) if event.actor_user_id else "",
                action=event.action,
                user_name=_name(people.get(event.target_user_id)) if event.target_user_id else "",
                detail=dict(event.detail or {}),
            )
            for event in events
        )
        return Page(items, int(total), page, size)
