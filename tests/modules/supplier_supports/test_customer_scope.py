"""Who sees which supports (2026-11-19): BI sees all, a salesperson their customers' and the
general ones, and someone without customers sees none."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import NotFoundError
from app.modules.salespeople.domain.entities import EVERYTHING, NOTHING, RosterEntry, SalesScope
from app.modules.supplier_supports.application.service import SupplierSupportService
from app.modules.supplier_supports.domain.entities import SupportData
from tests.modules.supplier_supports.conftest import FakeManagers, FixedCalendar, person

SELLER = person("vendedor@jdh.com.co")
LEADER = person("lider@jdh.com.co")
NOBODY = person("sin.cartera@jdh.com.co")
BI = person("comercial@jdh.com.co")  # manages ``apoyos`` in the fixtures


class FakeScopes:
    def __init__(self) -> None:
        self.scopes = {
            SELLER.email: SalesScope("mine", ("0051",), (), ("0051",)),
            LEADER.email: EVERYTHING,
        }

    async def scope_for(self, principal):
        return self.scopes.get(principal.email, NOTHING)


@pytest.fixture
def scoped(repo, lookup) -> SupplierSupportService:
    return SupplierSupportService(
        repository=repo,
        masters=lookup,
        managers=FakeManagers([BI.email]),
        calendar=FixedCalendar(),
        sales=FakeScopes(),
    )


def support(**values) -> SupportData:
    base = {
        "value_unit": "unidad",
        "kind": "tactico_cliente",
        "calc_method": "costo_neto",
        "supplier_value": Decimal("80"),
        "reference_cost": Decimal("100"),
        "target_margin_pct": Decimal("0.17"),
        "customer_nit": "800116299",
        "product_sku": "1128",
        "valid_from": date(2026, 7, 1),
        "valid_to": date(2027, 1, 30),
    }
    return SupportData(**{**base, **values})


async def test_each_person_sees_the_supports_of_their_customers(scoped, repo) -> None:
    mine = (await scoped.create(BI, support(), supplier_code="233")).support
    general = (
        await scoped.create(
            BI,
            support(
                kind="actividad_temporal",
                calc_method="pct_costo",
                supplier_value=Decimal("0.05"),
                customer_nit=None,
            ),
            supplier_code="233",
            confirm_global=True,
        )
    ).support
    other = replace(mine, id=uuid4(), data=replace(mine.data, customer_nit="900999999"))
    repo.items[other.id] = other
    repo.salespeople = {"800116299": "0051", "900999999": "0099"}

    async def seen(principal) -> set:
        page = await scoped.search(principal)
        return {view.support.id for view in page.items}

    # BI (manages apoyos) and Comercial's leaders see every support.
    assert await seen(BI) == {mine.id, general.id, other.id}
    assert await seen(LEADER) == {mine.id, general.id, other.id}
    # A salesperson: their customers' supports and the general ones.
    assert await seen(SELLER) == {mine.id, general.id}
    # Without customers, no supports at all.
    assert await seen(NOBODY) == set()
    assert [await scoped.customer_scope(item) for item in (BI, LEADER, SELLER, NOBODY)] == [
        "all",
        "all",
        "mine",
        "none",
    ]

    # The detail follows the same rule (404 outside).
    assert (await scoped.get(mine.id, SELLER)).support.id == mine.id
    assert (await scoped.get(general.id, SELLER)).support.id == general.id
    with pytest.raises(NotFoundError):
        await scoped.get(other.id, SELLER)
    with pytest.raises(NotFoundError):
        await scoped.get(general.id, NOBODY)
    assert (await scoped.get(other.id, LEADER)).support.id == other.id


async def test_a_group_support_is_seen_by_whoever_has_a_customer_of_the_group(scoped, repo) -> None:
    # 2026-11-20: the salesperson's customer joined the group after it was loaded.
    created = (await scoped.create(BI, support(), supplier_code="233")).support
    del repo.items[created.id]
    copy = replace(
        created,
        id=uuid4(),
        data=replace(
            created.data,
            customer_nit="900999999",
            customer_group="Grupo Goddard",
            group_wide=True,
        ),
    )
    repo.items[copy.id] = copy
    one_nit = replace(copy, id=uuid4(), data=replace(copy.data, group_wide=False))
    repo.items[one_nit.id] = one_nit
    no_nit = replace(copy, id=uuid4(), data=replace(copy.data, customer_nit=None))
    repo.items[no_nit.id] = no_nit
    repo.salespeople = {"800116299": "0051", "900999999": "0099"}
    repo.groups = {"800116299": "GRUPO GODDARD", "900999999": "Grupo Goddard"}

    page = await scoped.search(SELLER)

    # The group's copy and its row with no NIT, never a support of one NIT of the group.
    assert {view.support.id for view in page.items} == {copy.id, no_nit.id}
    assert (await scoped.get(copy.id, SELLER)).support.id == copy.id
    with pytest.raises(NotFoundError):
        await scoped.get(one_nit.id, SELLER)
    # Out of the group, a group's row with no NIT is no longer a general one.
    repo.groups = {}
    assert {view.support.id for view in (await scoped.search(SELLER)).items} == set()


async def test_a_branch_support_is_only_for_that_branchs_seller(scoped, repo) -> None:
    """2026-12-04 (Daniel): by branch, not by NIT. 0051 has branch 001 of the NIT and 0099
    branch 002; the NIT's support is for both, branch 002's only for 0099."""

    whole = (await scoped.create(BI, support(), supplier_code="233")).support
    theirs = replace(
        whole, id=uuid4(), data=replace(whole.data, customer_branch_id="002", product_sku="9")
    )
    repo.items[theirs.id] = theirs
    repo.branch_salespeople = {("800116299", "001"): "0051", ("800116299", "002"): "0099"}

    assert {view.support.id for view in (await scoped.search(SELLER)).items} == {whole.id}
    with pytest.raises(NotFoundError):
        await scoped.get(theirs.id, SELLER)
    assert (await scoped.get(whole.id, SELLER)).support.id == whole.id


class FakeSalesforce:
    async def sellers(self):
        return [
            RosterEntry("seller", "0099", "ZULUAGA EVA", team="Equipo B", regional="CENTRO"),
            RosterEntry("seller", "0051", "ARIAS LUZ", team="Equipo A", regional="ANTIOQUIA"),
            RosterEntry("seller", "0777", "SIN CLIENTES", regional="VARIOS"),
        ]


async def test_the_filters_offer_the_salespeople_with_customers(scoped, repo) -> None:
    # 2026-12-22: each with their regional and team; a salesperson only finds themselves.
    scoped.salesforce = FakeSalesforce()
    repo.salespeople = {"800116299": "0051", "900999999": "0099"}

    everyone = await scoped.salespeople(BI)

    assert [(item.code, item.team, item.regional) for item in everyone] == [
        ("0051", "Equipo A", "ANTIOQUIA"),
        ("0099", "Equipo B", "CENTRO"),
    ]
    assert [item.code for item in await scoped.salespeople(SELLER)] == ["0051"]
    assert await scoped.salespeople(NOBODY) == []


async def test_the_search_takes_the_salespeople_picked(scoped, repo) -> None:
    await scoped.search(BI, seller_codes=[" 0051 ", "0051", "0099"])
    assert repo.last_search.seller_codes == ("0051", "0099")
    # None is no filter; an empty list matches nothing, it never means everybody.
    await scoped.search(BI, seller_codes=[])
    assert repo.last_search.seller_codes == ()
    await scoped.search(BI)
    assert repo.last_search.seller_codes is None
