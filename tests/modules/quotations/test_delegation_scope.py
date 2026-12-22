"""The quoter with the delegations' scope (Delegación de clientes, 2026-12-21).

- A delegated salesperson never gives a coordinator's powers.
- A classification ``all`` gives every customer in the quoter and never in list updates.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.core.errors import ForbiddenError
from app.modules.quotations.domain import vocabulary
from app.modules.salespeople.domain.entities import EVERYTHING, SalesScope
from tests.modules.quotations.conftest import NIT, branch, sale
from tests.modules.quotations.test_sales_scope import FakeSales
from tests.modules.supplier_supports.conftest import FakeManagers, person

OTHER_NIT = "800125313"  # a customer of 0099


@pytest.fixture
def sales(service, warehouse) -> FakeSales:
    fake = FakeSales()
    service.sales = fake
    warehouse.branch_rows[OTHER_NIT] = [
        branch(legal_name="SUMMAR", salesperson_code="0099", salesperson_name="OTRO")
    ]
    warehouse.sales[OTHER_NIT] = [sale()]
    return fake


def _covering(base: SalesScope, *codes: str) -> SalesScope:
    """``base`` plus delegated salespeople, as ``DelegatedSalesScope`` builds it."""

    return replace(
        base,
        scope="mine" if base.scope == "none" else base.scope,
        codes=tuple(sorted({*(base.codes or ()), *codes})),
        delegated_codes=codes,
    )


async def test_a_delegated_salesperson_never_gives_a_coordinators_powers(
    service, sales, repository, advisor, approver
) -> None:
    seller = person("vendedor.otro.equipo@jdh.com.co")
    service.managers = FakeManagers([advisor.email, seller.email, approver.email])
    sales.scopes[advisor.email] = EVERYTHING
    team_customer = await service.create(advisor, NIT, 6)
    sales.scopes[seller.email] = SalesScope("mine", ("0099",), (), ("0099",))
    made_by_0099 = await service.create(seller, OTHER_NIT, 6)
    # Made by someone else for a customer of 0099 (the other team).
    other_customer = replace(
        made_by_0099.quotation,
        id=made_by_0099.quotation.id.__class__(int=7),
        created_by_id=approver.user_id,
    )
    repository.items[other_customer.id] = replace(made_by_0099, quotation=other_customer)
    moved = replace(team_customer.quotation, created_by_id=approver.user_id)
    repository.items[moved.id] = replace(team_customer, quotation=moved)
    # Coordinator of 0051, covering 0099 of another team.
    sales.scopes[advisor.email] = _covering(SalesScope("team", (), ("S01",), ("0051",)), "0099")

    page = await service.list(
        advisor, mine=False, status=None, customer_nit=None, q=None, page=1, size=20
    )

    assert [item.id for item in page.items] == [moved.id]
    for outside in (made_by_0099.quotation.id, other_customer.id):
        with pytest.raises(ForbiddenError):
            await service.get(advisor, outside)
    assert not await service.can_edit(advisor, made_by_0099.quotation)
    # Their own team still works as before.
    assert (await service.get(advisor, moved.id)).quotation.id == moved.id


async def test_a_delegated_salesperson_alone_is_no_team(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = _covering(SalesScope("none"), "0099")

    permissions = await service.permissions(advisor)

    assert permissions.sales_scope == "mine" and permissions.team_scope is None


def _all_in_the_quoter(*codes: str) -> SalesScope:
    lists = SalesScope("mine", (), (), codes, delegated_codes=codes)
    return replace(lists, scope="all", codes=None, list_scope=lists)


async def test_all_gives_every_customer_in_the_quoter_and_never_in_list_updates(
    service, sales, advisor
) -> None:
    sales.scopes[advisor.email] = _all_in_the_quoter("0099")

    quoter, _ = await service.customers(advisor, "all", None, 1, 20)
    lists, _ = await service.customers(advisor, "all", None, 1, 20, kind=vocabulary.LIST_UPDATE)

    assert {item.nit for item in quoter.items} == {NIT, OTHER_NIT}
    assert [item.nit for item in lists.items] == [OTHER_NIT]
    assert (await service.create(advisor, NIT, 6)).quotation.seller_scope is None
    with pytest.raises(ForbiddenError, match="cartera"):
        await service.create_list_update(advisor, customer_nit=NIT)


async def test_all_without_delegations_opens_no_list_update(service, sales, advisor) -> None:
    sales.scopes[advisor.email] = _all_in_the_quoter()

    lists, _ = await service.customers(advisor, "all", None, 1, 20, kind=vocabulary.LIST_UPDATE)

    assert lists.items == ()
    with pytest.raises(ForbiddenError):
        await service.create_list_update(advisor, customer_nit=NIT)
