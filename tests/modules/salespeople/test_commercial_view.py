"""Vista comercial: BI and the administrators act as a person of the commercial master."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import ForbiddenError, NotFoundError
from app.modules.areas.application.service import AreaService
from app.modules.areas.domain.entities import Area, AreaRole
from app.modules.identity.domain.principal import (
    COORDINATOR_VIEW,
    DIRECTOR_VIEW,
    NOBODY,
    SELLER_VIEW,
    ViewSubject,
)
from app.modules.salespeople.application.commercial_view import CommercialViewService
from app.modules.salespeople.application.service import SalesScopeService
from app.modules.salespeople.domain.entities import ALL, MINE, SUPERVISOR, TEAM, RosterEntry
from tests.modules.fakes import principal
from tests.modules.salespeople.test_scope import (
    ANA,
    FakeAccess,
    FakeAudit,
    FakeLinks,
    FakeRoster,
    FakeUsers,
)

NOW = datetime(2026, 12, 18, 9, tzinfo=UTC)


class ViewRoster(FakeRoster):
    async def directors(self):
        return [RosterEntry(SUPERVISOR, "D01", "DIRECTORA COMERCIAL", "directora@jdh.com.co")]


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, tuple[str, int]] = {}

    async def get(self, actor_id):
        row = self.rows.get(actor_id)
        return row[0] if row else None

    async def save(self, actor_id, text, ttl):
        self.rows[actor_id] = (text, ttl)

    async def delete(self, actor_id):
        self.rows.pop(actor_id, None)


class ViewAccess(FakeAccess, FakeAudit):
    def __init__(self) -> None:
        FakeAccess.__init__(self)
        FakeAudit.__init__(self)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def people():
    return {
        "bi": principal("analista.bi@jdh.com.co"),
        "admin": principal("admin@jdh.com.co", admin=True),
        "ana": principal(ANA),
        "otro": principal("otro@jdh.com.co"),
    }


@pytest.fixture
def world(people):
    store, roster, access, clock = MemoryStore(), ViewRoster(), ViewAccess(), Clock()
    access.put(people["bi"], "bi")
    users = FakeUsers(people["ana"], people["bi"], people["admin"])
    service = CommercialViewService(store, roster, users, access, ("bi",), clock=clock)
    return service, store, roster, access, clock


async def test_bi_and_the_administrators_may_use_the_view_and_nobody_else(world, people) -> None:
    service, *_ = world

    assert await service.can_use(people["bi"])
    assert await service.can_use(people["admin"])
    assert not await service.can_use(people["otro"])
    with pytest.raises(ForbiddenError):
        await service.start(people["otro"], SELLER_VIEW, "0051")


async def test_starting_the_view_keeps_the_person_for_eight_hours(world, people) -> None:
    service, store, _, access, _ = world

    view = await service.start(people["bi"], SELLER_VIEW, " 0051 ")

    assert view.subject == ViewSubject(
        SELLER_VIEW, "0051", "PEREZ ANA", ANA, people["ana"].user_id, "Asesor comercial"
    )
    assert view.expires_at == NOW + timedelta(hours=8)
    assert store.rows[people["bi"].user_id][1] == 8 * 3600
    assert access.events == [
        ("commercial_view_started", {"kind": "seller", "code": "0051", "name": "PEREZ ANA"})
    ]


async def test_a_person_without_a_platform_user_takes_the_role_of_their_kind(world, people) -> None:
    service, *_ = world

    seller = await service.start(people["bi"], SELLER_VIEW, "0052")
    director = await service.start(people["bi"], DIRECTOR_VIEW, "D01")

    assert seller.subject.user_id is None
    assert seller.subject.role_name == "Asesor comercial"
    assert director.subject.role_name == "Director"


async def test_only_active_people_of_the_master_can_be_viewed(world, people) -> None:
    service, *_ = world

    with pytest.raises(NotFoundError):
        await service.start(people["bi"], SELLER_VIEW, "0010")
    with pytest.raises(NotFoundError):
        await service.start(people["bi"], COORDINATOR_VIEW, "9999")


async def test_the_view_acts_as_the_person_and_keeps_the_real_author(world, people) -> None:
    service, *_ = world
    await service.start(people["admin"], SELLER_VIEW, "0051")

    acting = await service.apply(people["admin"])

    assert acting.user_id == people["admin"].user_id
    assert acting.email == "admin@jdh.com.co"
    assert not acting.is_platform_admin
    assert acting.access_user_id == people["ana"].user_id
    assert acting.identity_email == ANA


async def test_a_viewed_person_without_user_owns_nothing(world, people) -> None:
    service, *_ = world
    await service.start(people["bi"], SELLER_VIEW, "0052")

    acting = await service.apply(people["bi"])

    assert acting.access_user_id == NOBODY
    assert acting.identity_email == ""


async def test_the_view_ends_when_it_expires_or_when_left(world, people) -> None:
    service, store, _, access, clock = world
    await service.start(people["bi"], SELLER_VIEW, "0051")

    clock.now = NOW + timedelta(hours=8)
    assert await service.apply(people["bi"]) == people["bi"]
    assert people["bi"].user_id not in store.rows

    await service.start(people["bi"], SELLER_VIEW, "0051")
    await service.stop(people["bi"])
    assert await service.current(people["bi"]) is None
    assert access.events[-1][0] == "commercial_view_ended"


async def test_losing_bi_ends_the_view(world, people) -> None:
    service, store, _, access, _ = world
    await service.start(people["bi"], SELLER_VIEW, "0051")

    access.areas.clear()

    assert await service.apply(people["bi"]) == people["bi"]
    assert store.rows == {}


async def test_people_are_found_by_name_code_or_team(world, people) -> None:
    service, *_ = world

    sellers = await service.people(people["bi"], SELLER_VIEW, "gomez")
    directors = await service.people(people["bi"], DIRECTOR_VIEW, None)

    assert [(p.code, p.has_user) for p in sellers] == [("0052", False)]
    assert [p.code for p in directors] == ["D01"]
    assert [p.code for p in await service.people(people["bi"], SELLER_VIEW, None)] == [
        "0052",
        "0099",
        "0051",
    ]


# ---------------------------------------------------------------- scope under the view


@pytest.fixture
def scopes(people):
    links, roster, access = FakeLinks(), ViewRoster(), FakeAccess()
    access.put(people["bi"], "bi")
    users = FakeUsers(*people.values())
    return SalesScopeService(links, roster, users, access, None, ("bi",), ("comercial",))


def _viewing(who, kind, code, email=None):
    return who.viewing(ViewSubject(kind, code, None, email, None, "Asesor comercial"))


async def test_a_viewed_seller_sees_only_their_customers(scopes, people) -> None:
    scope = await scopes.scope_for(_viewing(people["bi"], SELLER_VIEW, "0051", ANA))

    assert scope.scope == MINE
    assert scope.codes == ("0051",)


async def test_a_viewed_coordinator_sees_their_team(scopes, people) -> None:
    scope = await scopes.scope_for(_viewing(people["bi"], COORDINATOR_VIEW, "S01"))

    assert scope.scope == TEAM
    assert scope.codes == ("0051", "0052")


async def test_a_viewed_director_sees_every_customer(scopes, people) -> None:
    scope = await scopes.scope_for(_viewing(people["bi"], DIRECTOR_VIEW, "D01"))

    assert scope.scope == ALL
    assert scope.is_all


# ---------------------------------------------------------------- areas under the view


class AreaRepo:
    def __init__(self, comercial: Area, roles: list[AreaRole], memberships) -> None:
        self.comercial = comercial
        self.roles = roles
        self.memberships = memberships

    async def list_areas_for_user(self, user_id):
        return self.memberships.get(user_id, [])

    async def get_by_slug(self, slug):
        return self.comercial if slug == self.comercial.slug else None

    async def list_roles(self, area_id):
        return self.roles

    async def get_role_permissions(self, role_ids):
        return {role_id: {"cotizador": "manage"} for role_id in role_ids}

    async def list_module_overrides(self):
        return {}


def _area(slug: str) -> Area:
    return Area(
        id=uuid.uuid4(),
        slug=slug,
        name=slug.title(),
        remit=None,
        icon=None,
        sort_order=0,
        responsible_user_id=None,
        created_at=NOW,
        updated_at=NOW,
    )


def _role(area: Area, name: str) -> AreaRole:
    return AreaRole(id=uuid.uuid4(), area_id=area.id, name=name, created_at=NOW, updated_at=NOW)


async def test_a_viewed_person_without_user_gets_the_role_of_their_kind(people) -> None:
    comercial, bi = _area("comercial"), _area("bi")
    seller_role = _role(comercial, "Asesor comercial")
    repo = AreaRepo(
        comercial,
        [_role(comercial, "Coordinador"), seller_role],
        {people["bi"].user_id: [(bi, _role(bi, "Analista"))]},
    )
    service = AreaService(repo, users=None)  # type: ignore[arg-type]

    profile = await service.profile(_viewing(people["bi"], SELLER_VIEW, "0052"))

    assert set(profile.areas) == {"comercial"}
    assert profile.areas["comercial"].role_id == seller_role.id


async def test_a_viewed_person_with_a_user_keeps_their_own_areas(people) -> None:
    comercial = _area("comercial")
    role = _role(comercial, "Coordinador")
    repo = AreaRepo(comercial, [role], {people["ana"].user_id: [(comercial, role)]})
    service = AreaService(repo, users=None)  # type: ignore[arg-type]
    viewing = people["bi"].viewing(
        ViewSubject(SELLER_VIEW, "0051", None, ANA, people["ana"].user_id, "Asesor comercial")
    )

    profile = await service.profile(viewing)

    assert profile.areas["comercial"].role_id == role.id
