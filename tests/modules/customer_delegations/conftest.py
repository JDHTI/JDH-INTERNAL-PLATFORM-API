"""In-memory world of the customer delegations: areas, users, the sales force and the store."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from app.core.errors import NotFoundError
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.areas.infrastructure.policies import (
    AnyPermissionPolicy,
    ExplicitGrantPolicy,
    PermissionPolicy,
)
from app.modules.customer_delegations.application.service import CustomerDelegationService
from app.modules.customer_delegations.domain.entities import (
    ALL,
    ASSIGNED,
    Classification,
    ClassifiedUser,
    SellerDelegation,
)
from app.modules.salespeople.application.service import SalesScopeService
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.salespeople.test_scope import FakeLinks, FakeRoster

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 15, tzinfo=UTC)
ANA = "ana.vendedora@jdh.com.co"


class Calendar:
    def __init__(self) -> None:
        self.day = TODAY

    def today(self) -> date:
        return self.day


class FakeDelegationRepository:
    def __init__(self) -> None:
        self.classifications: dict[uuid.UUID, Classification] = {}
        self.people: dict[uuid.UUID, ClassifiedUser] = {}
        self.rows: dict[uuid.UUID, SellerDelegation] = {}

    def seed(self, name: str, key: str, level: str) -> Classification:
        item = Classification(uuid.uuid4(), key, name, None, level, True, None, NOW, None, NOW)
        self.classifications[item.id] = item
        return item

    async def list_classifications(self, include_inactive, today):
        counts: dict[uuid.UUID, int] = {}
        for row in self.people.values():
            if row.in_force(today):
                counts[row.classification_id] = counts.get(row.classification_id, 0) + 1
        return [
            replace(item, user_count=counts.get(item.id, 0))
            for item in sorted(self.classifications.values(), key=lambda item: item.name)
            if include_inactive or item.is_active
        ]

    async def get_classification(self, classification_id):
        return self.classifications.get(classification_id)

    async def classification_taken(self, name, key, exclude_id=None):
        return any(
            item.id != exclude_id
            and (item.name.lower() == name.strip().lower() or (key and item.key == key))
            for item in self.classifications.values()
        )

    async def create_classification(self, *, key, name, description, access_level, actor_id):
        item = Classification(
            uuid.uuid4(), key, name, description, access_level, True, actor_id, NOW, actor_id, NOW
        )
        self.classifications[item.id] = item
        return item

    async def update_classification(
        self, classification_id, *, name, description, is_active, actor_id
    ):
        item = replace(
            self.classifications[classification_id],
            name=name,
            description=description,
            is_active=is_active,
            updated_by_id=actor_id,
        )
        self.classifications[classification_id] = item
        return item

    async def open_classification(self, user_id):
        return next(
            (row for row in self.people.values() if row.user_id == user_id and row.is_open), None
        )

    async def classified(self):
        return list(reversed(self.people.values()))

    async def create_classified(
        self, *, user_id, classification_id, valid_from, valid_until, note, actor_id
    ):
        assert await self.open_classification(user_id) is None, "one open per person"
        row = ClassifiedUser(
            uuid.uuid4(), user_id, classification_id, valid_from, valid_until, note, actor_id, NOW
        )
        self.people[row.id] = row
        return row

    async def update_classified(
        self, classified_id, *, classification_id, valid_from, valid_until, note
    ):
        if classified_id not in self.people:
            raise NotFoundError("La persona no está clasificada")
        row = replace(
            self.people[classified_id],
            classification_id=classification_id,
            valid_from=valid_from,
            valid_until=valid_until,
            note=note,
        )
        self.people[classified_id] = row
        return row

    async def end_classified(self, classified_id, *, at, actor_id):
        row = replace(self.people[classified_id], ended_at=at, ended_by_id=actor_id)
        self.people[classified_id] = row
        return row

    async def delegations(self, user_ids=None, *, include_ended=True):
        wanted = None if user_ids is None else set(user_ids)
        return [
            row
            for row in sorted(self.rows.values(), key=lambda row: row.valid_from, reverse=True)
            if (wanted is None or row.user_id in wanted) and (include_ended or row.ended_at is None)
        ]

    async def delegations_of_codes(self, codes):
        return [
            row for row in self.rows.values() if row.seller_code in codes and row.ended_at is None
        ]

    async def get_delegation(self, delegation_id):
        return self.rows.get(delegation_id)

    async def create_delegations(
        self, user_id, codes, *, valid_from, valid_until, reason, actor_id
    ):
        made = []
        for code in codes:
            row = SellerDelegation(
                uuid.uuid4(), user_id, code, valid_from, valid_until, reason, actor_id, NOW
            )
            self.rows[row.id] = row
            made.append(row)
        return made

    async def update_delegation(self, delegation_id, *, valid_until, reason):
        row = replace(self.rows[delegation_id], valid_until=valid_until, reason=reason)
        self.rows[delegation_id] = row
        return row

    async def end_delegations(self, delegation_ids, *, at, actor_id):
        ended = []
        for delegation_id in delegation_ids:
            row = self.rows[delegation_id]
            if row.ended_at is None:
                row = replace(row, ended_at=at, ended_by_id=actor_id)
                self.rows[delegation_id] = row
                ended.append(row)
        return ended


class World:
    """BI, Comercial and the call center, with the real area rules and policies."""

    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.area_repository = FakeAreaRepository()
        self.area_repository.default_grants = None
        self.areas = AreaService(self.area_repository, self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        for slug, name in (("bi", "BI"), ("comercial", "Comercial"), ("call-center", "Call")):
            asyncio.run(self.areas.create_area(CreateAreaCommand(slug=slug, name=name), self.admin))
        self.links = FakeLinks()
        self.roster = FakeRoster()
        self.calendar = Calendar()
        self.repository = FakeDelegationRepository()
        self.supernumerario = self.repository.seed("Supernumerario", "supernumerario", ASSIGNED)
        self.reemplazo = self.repository.seed("Reemplazo", "reemplazo", ASSIGNED)
        self.call_center = self.repository.seed(
            "Asesora de call center", "asesora-de-call-center", ALL
        )
        self.directors = ExplicitGrantPolicy(self.areas, "comercial", "comercial-director")
        self.scopes = SalesScopeService(
            links=self.links,
            roster=self.roster,
            users=self.directory,
            access=self.areas,
            audit=self.areas,
            all_area_slugs=("bi", "call-center"),
            leader_area_slugs=("comercial",),
            directors=self.directors,
        )
        self.service = CustomerDelegationService(
            repository=self.repository,
            users=self.directory,
            roster=self.roster,
            scopes=self.scopes,
            access=PermissionPolicy(self.areas, None, "delegacion-clientes"),
            directors=self.directors,
            quoter=AnyPermissionPolicy(
                PermissionPolicy(self.areas, None, "cotizador"),
                PermissionPolicy(self.areas, None, "actualizacion-listas"),
            ),
            audit=self.areas,
            calendar=self.calendar,
        )
        # What ends, ends on the calendar's day, whatever day the tests run.
        self.service._now = lambda: datetime.combine(self.calendar.day, NOW.timetz())
        self._roles: dict[tuple[str, str], uuid.UUID] = {}

    def member(self, area: str, email: str, grants: list[tuple[str, str]], role: str = ""):
        """Sign a person in and make them a member of ``area`` with a role of ``grants``."""

        person = self.directory.sign_in(email)
        name = role or f"Rol {email}"
        key = (area, name)
        if key not in self._roles:
            made = asyncio.run(self.areas.create_role(area, name, self.admin))
            asyncio.run(self.areas.set_role_permissions(area, made.id, grants, self.admin))
            self._roles[key] = made.id
        asyncio.run(self.areas.add_member(area, email, self._roles[key], self.admin))
        return person

    def leader(self, area: str, email: str):
        """Sign a person in as the leader of ``area``."""

        person = self.directory.sign_in(email)
        roles = asyncio.run(self.areas.list_roles(area, self.admin))
        leader = next(role for role in roles if role.is_leader)
        asyncio.run(self.areas.add_member(area, email, leader.id, self.admin))
        return person

    def advisor(self, email: str):
        """A Comercial advisor who quotes (``cotizador`` manage)."""

        return self.member("comercial", email, [("cotizador", "manage")], "Asesor comercial")


@pytest.fixture
def world() -> World:
    return World()
