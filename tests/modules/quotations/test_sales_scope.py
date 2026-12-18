"""The quoter applies each person's sales scope on the server."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.core.errors import ForbiddenError
from app.modules.identity.domain.principal import ViewSubject
from app.modules.quotations.domain.entities import TemporaryCustomer
from app.modules.salespeople.domain.entities import EVERYTHING, NOTHING, SalesScope
from tests.modules.quotations.conftest import NIT
from tests.modules.supplier_supports.conftest import FakeManagers, person


def local(service, principal, quotation_id, version):
    return service.add_local_line(
        principal,
        quotation_id,
        version,
        description="Pan tajado",
        supplier_name=None,
        price=12000,
        vat_pct=5,
    )


class FakeSales:
    def __init__(self) -> None:
        self.scopes: dict[str, SalesScope] = {}

    async def scope_for(self, principal):
        return self.scopes.get(principal.email, NOTHING)


@pytest.fixture
def sales(service) -> FakeSales:
    fake = FakeSales()
    service.sales = fake
    return fake


async def test_customers_are_decided_by_the_scope_not_the_client(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = SalesScope("mine", ("0051",), (), ("0051",))

    page, linked = await service.customers(advisor, "all", None, 1, 20)

    assert [item.nit for item in page.items] == [NIT] and linked

    sales.scopes[advisor.email] = NOTHING
    page, linked = await service.customers(advisor, "all", None, 1, 20)
    assert page.items == () and not linked


async def test_everyone_scope_still_chooses_mine_or_all(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = SalesScope("all", ("0051",), (), None)

    mine, _ = await service.customers(advisor, "mine", None, 1, 20)
    every, _ = await service.customers(advisor, "all", None, 1, 20)

    assert [item.nit for item in mine.items] == [NIT]
    assert len(every.items) == 2


async def test_quoting_a_customer_outside_the_portfolio_is_refused(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = SalesScope("mine", ("0099",), (), ("0099",))

    with pytest.raises(ForbiddenError):
        await service.create(advisor, NIT, 6)

    sales.scopes[advisor.email] = SalesScope("mine", ("0051",), (), ("0051",))
    detail = await service.create(advisor, NIT, 6)
    assert detail.quotation.salesperson_code == "0051"


@pytest.mark.parametrize(
    "scope",
    [
        EVERYTHING,
        SalesScope("mine", ("0051",), (), ("0051",)),
    ],
)
async def test_an_advisor_sees_only_the_quotations_they_created(
    service, sales, repository, advisor, approver, scope
) -> None:
    sales.scopes[advisor.email] = EVERYTHING
    detail = await service.create(advisor, NIT, 6)
    # Same customer and salesperson, made by someone else.
    other = replace(
        detail.quotation, id=detail.quotation.id.__class__(int=1), created_by_id=approver.user_id
    )
    repository.items[other.id] = replace(detail, quotation=other)

    sales.scopes[advisor.email] = scope
    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert [q.id for q in page.items] == [detail.quotation.id]
    assert (await service.get(advisor, detail.quotation.id)).quotation.id == detail.quotation.id
    with pytest.raises(ForbiddenError):
        await service.get(advisor, other.id)

    # The validator still reads both.
    every = await service.list(
        approver, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert every.total == 2


async def test_permissions_report_the_scope(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = SalesScope("team", (), ("S01",), ("0051",))

    assert (await service.permissions(advisor)).sales_scope == "team"


async def _two_quotations(service, sales, repository, advisor, approver):
    """One made by ``approver`` for a customer of seller 0051, one for seller 0099."""

    sales.scopes[advisor.email] = EVERYTHING
    detail = await service.create(advisor, NIT, 6)
    made_by_other = replace(detail.quotation, created_by_id=approver.user_id)
    team = replace(made_by_other, id=detail.quotation.id.__class__(int=1))
    outside = replace(
        made_by_other, id=detail.quotation.id.__class__(int=2), salesperson_code="0099"
    )
    del repository.items[detail.quotation.id]
    for quotation in (team, outside):
        repository.items[quotation.id] = replace(detail, quotation=quotation)
    return team, outside


async def test_a_coordinator_sees_the_quotations_of_their_sellers_but_edits_none(
    service, sales, repository, advisor, approver
) -> None:
    team, outside = await _two_quotations(service, sales, repository, advisor, approver)
    sales.scopes[advisor.email] = SalesScope("team", (), ("S01",), ("0051",))

    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert [q.id for q in page.items] == [team.id]
    seen = await service.get(advisor, team.id)
    assert not await service.can_edit(advisor, seen.quotation)
    with pytest.raises(ForbiddenError):
        await service.get(advisor, outside.id)
    mine = await service.list(
        advisor, mine=True, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert mine.items == ()

    permissions = await service.permissions(advisor)
    assert permissions.can_see_team and permissions.team_scope == "assigned"


async def test_a_coordinator_sees_and_edits_what_their_sellers_create(
    service, sales, repository, advisor
) -> None:
    # 2026-12-10: full permission on what the team creates, a temporary customer's included
    # (no salesperson on the quotation), to check those quotations too.
    seller = person("vendedor@jdh.com.co")
    stranger = person("otro.vendedor@jdh.com.co")
    service.managers = FakeManagers([advisor.email, seller.email, stranger.email])
    sales.scopes[seller.email] = SalesScope("mine", ("0077",), (), ("0077",))
    sales.scopes[stranger.email] = SalesScope("mine", ("0099",), (), ("0099",))
    customer = TemporaryCustomer(name="Panadería Nueva", legal_name="Nueva SAS")
    made = await service.create(
        seller, None, 12, temporary_customer=customer, billing_center_code="004"
    )
    other = await service.create(
        stranger, None, 12, temporary_customer=customer, billing_center_code="004"
    )
    assert made.quotation.creator_seller_codes == ("0077",)
    assert made.quotation.salesperson_code is None
    # Coordinator of 0077 (and of 0051, whose customers they already saw).
    sales.scopes[advisor.email] = SalesScope("team", (), ("S01",), ("0051", "0077"))

    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )

    assert [q.id for q in page.items] == [made.quotation.id]
    seen = await service.get(advisor, made.quotation.id)
    assert await service.can_edit(advisor, seen.quotation)
    added = await local(service, advisor, made.quotation.id, 1)
    assert added.lines[-1].sku == "LOC-1"
    sent = await service.send_to_customer(advisor, made.quotation.id, 2)
    assert sent.quotation.status == "enviada" and sent.quotation.sent_by == advisor.email
    with pytest.raises(ForbiddenError):
        await service.get(advisor, other.quotation.id)


async def test_in_the_commercial_view_a_seller_works_on_what_bi_made_as_them(
    service, sales, repository
) -> None:
    # 2026-12-18: BI acts as seller 0077 (no platform user); the quotation is theirs to work
    # on in the view, while its author stays the real person.
    analyst = person("analista.bi@jdh.com.co")
    stranger = person("otro.vendedor@jdh.com.co")
    viewing = analyst.viewing(ViewSubject("seller", "0077", None, None, None, "Asesor comercial"))
    service.managers = FakeManagers([analyst.email, stranger.email])
    sales.scopes[analyst.email] = SalesScope("mine", ("0077",), (), ("0077",))
    sales.scopes[stranger.email] = SalesScope("mine", ("0099",), (), ("0099",))
    customer = TemporaryCustomer(name="Panadería Nueva", legal_name="Nueva SAS")
    made = await service.create(
        viewing, None, 12, temporary_customer=customer, billing_center_code="004"
    )
    other = await service.create(
        stranger, None, 12, temporary_customer=customer, billing_center_code="004"
    )

    page = await service.list(
        viewing, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )

    assert [q.id for q in page.items] == [made.quotation.id]
    assert made.quotation.created_by == analyst.email
    assert made.quotation.created_by_id == analyst.user_id
    assert made.quotation.creator_seller_codes == ("0077",)
    assert await service.can_edit(viewing, made.quotation)
    with pytest.raises(ForbiddenError):
        await service.get(viewing, other.quotation.id)


class ReadOnly:
    """The role «Coordinador» (2026-11-23): ``read`` on the quoter, no ``manage``."""

    async def is_manager(self, principal) -> bool:
        return False

    async def can_read(self, principal) -> bool:
        return True


async def test_a_read_only_coordinator_lists_and_opens_the_team_quotations(
    service, sales, repository, advisor, approver
) -> None:
    team, _ = await _two_quotations(service, sales, repository, advisor, approver)
    sales.scopes[advisor.email] = SalesScope("team", (), ("S01",), ("0051",))
    service.managers = ReadOnly()

    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert [q.id for q in page.items] == [team.id]
    assert (await service.get(advisor, team.id)).quotation.id == team.id
    permissions = await service.permissions(advisor)
    assert not permissions.can_manage and permissions.team_scope == "assigned"


class Directors:
    def __init__(self, *emails: str) -> None:
        self.emails = set(emails)

    async def is_manager(self, principal) -> bool:
        return principal.email in self.emails


async def test_a_director_sees_every_quotation_and_edits_only_their_own(
    service, sales, repository, advisor, approver
) -> None:
    team, outside = await _two_quotations(service, sales, repository, advisor, approver)
    sales.scopes[advisor.email] = NOTHING
    service.directors = Directors(advisor.email)

    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )
    assert {q.id for q in page.items} == {team.id, outside.id}
    seen = await service.get(advisor, outside.id)
    assert not await service.can_edit(advisor, seen.quotation)
    assert await service.can_edit(approver, seen.quotation)

    permissions = await service.permissions(advisor)
    assert permissions.can_see_team and permissions.team_scope == "all"


async def test_someone_who_sees_only_their_own_has_no_team_scope(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = SalesScope("mine", ("0051",), (), ("0051",))

    permissions = await service.permissions(advisor)

    assert not permissions.can_see_team and permissions.team_scope is None
