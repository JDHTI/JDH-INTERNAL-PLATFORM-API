"""Quotations and list updates made by delegation (Delegación de clientes, 2026-12-21).

- The delegate creates, sees and edits them while the delegation is in force.
- The holder of the salesperson and the holder's coordinator see and edit them.
- Once the delegation ends the delegate only reads them: they passed to the holder.
- A refusal says the delegation ended, and when.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.errors import ForbiddenError
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.quotations.domain import vocabulary
from app.modules.salespeople.domain.entities import NOTHING, SalesScope
from tests.modules.quotations.conftest import NIT
from tests.modules.quotations.test_http import AllowAll
from tests.modules.quotations.test_sales_scope import FakeSales, local
from tests.modules.supplier_supports.conftest import FakeManagers, person

LAST_DAY = date(2026, 12, 20)


class NamedSales(FakeSales):
    """The scope resolver with the salespeople's names, as ``DelegatedSalesScope`` gives."""

    async def seller_names(self, codes):
        names = {"0051": "PEREZ ANA", "0099": "OTRO"}
        return {code: names[code] for code in codes if code in names}


@pytest.fixture
def people(service):
    delegate = person("supernumeraria@jdh.com.co")
    holder = person("ana.vendedora@jdh.com.co")
    coordinator = person("coordinador@jdh.com.co")
    stranger = person("otro.vendedor@jdh.com.co")
    emails = [p.email for p in (delegate, holder, coordinator, stranger)]
    service.managers = FakeManagers(emails)
    service.list_managers = FakeManagers(emails)
    return delegate, holder, coordinator, stranger


@pytest.fixture
def sales(service, people) -> NamedSales:
    delegate, holder, coordinator, stranger = people
    fake = NamedSales()
    service.sales = fake
    # The delegate covers 0051 (PEREZ ANA) and has no portfolio of their own.
    fake.scopes[delegate.email] = SalesScope(
        "mine", (), (), ("0051",), delegated_codes=("0051",), delegated=(("0051", LAST_DAY),)
    )
    fake.scopes[holder.email] = SalesScope("mine", ("0051",), (), ("0051",))
    fake.scopes[coordinator.email] = SalesScope("team", (), ("S01",), ("0051", "0052"))
    fake.scopes[stranger.email] = SalesScope("mine", ("0099",), (), ("0099",))
    return fake


def _ended(sales: NamedSales, delegate) -> None:
    sales.scopes[delegate.email] = replace(NOTHING, ended_delegations=(("0051", LAST_DAY),))


async def _listed(service, who, kind=vocabulary.QUOTATION, mine=False):
    page = await service.list(
        who, mine=mine, status=None, customer_nit=None, q=None, page=1, size=20, kind=kind
    )
    return [item.id for item in page.items]


async def test_the_delegate_quotes_and_the_holder_and_coordinator_see_and_edit(
    service, sales, people
) -> None:
    delegate, holder, coordinator, stranger = people

    made = await service.create(delegate, NIT, 6)

    quotation = made.quotation
    assert quotation.created_by_id == delegate.user_id
    assert quotation.salesperson_code == "0051"
    assert quotation.delegated_seller_codes == ("0051",)
    assert quotation.creator_seller_codes == ()
    assert await service.delegated_from(quotation) == [("0051", "PEREZ ANA")]
    for who in (delegate, holder, coordinator):
        assert await _listed(service, who) == [quotation.id], who.email
        assert await service.can_edit(who, quotation), who.email
    # «Mías» of the holder includes what was made for their customers.
    assert await _listed(service, holder, mine=True) == [quotation.id]
    edited = await local(service, holder, quotation.id, 1)
    assert edited.lines[-1].sku == "LOC-1"
    added = await local(service, coordinator, quotation.id, 2)
    assert added.quotation.version == 3
    assert await _listed(service, stranger) == []
    with pytest.raises(ForbiddenError):
        await service.get(stranger, quotation.id)


async def test_once_the_delegation_ends_the_delegate_only_reads_and_the_holder_goes_on(
    service, sales, people
) -> None:
    delegate, holder, _, _ = people
    made = await service.create(delegate, NIT, 6)
    _ended(sales, delegate)

    seen = await service.get(delegate, made.quotation.id)

    assert seen.quotation.id == made.quotation.id
    assert not await service.can_edit(delegate, seen.quotation)
    with pytest.raises(ForbiddenError, match=r"La delegación terminó: la cotización pasó a "):
        await local(service, delegate, made.quotation.id, 1)
    with pytest.raises(ForbiddenError, match=r"PEREZ ANA \(0051\)"):
        await service.send_to_customer(delegate, made.quotation.id, 1)
    assert (await local(service, holder, made.quotation.id, 1)).quotation.version == 2


async def test_the_refusal_says_the_delegation_ended_and_when(service, sales, people) -> None:
    delegate, *_ = people
    _ended(sales, delegate)

    message = (
        f"La delegación de PEREZ ANA (0051) terminó el 20/12/2026: el cliente {NIT} ya no está "
        "en tu cartera"
    )
    with pytest.raises(ForbiddenError, match=f"^{re.escape(message)}$"):
        await service.create(delegate, NIT, 6)

    with pytest.raises(ForbiddenError, match="terminó el 20/12/2026"):
        await service.create_list_update(delegate, customer_nit=NIT)
    # Without an ended delegation the refusal stays as it was.
    with pytest.raises(ForbiddenError, match=f"^El cliente {NIT} no está en tu cartera$"):
        await service.create(people[3], NIT, 6)


async def test_delegated_customers_and_the_delegated_salespeople(service, sales, people) -> None:
    delegate, holder, *_ = people

    page, linked = await service.customers(delegate, "delegated", None, 1, 20)
    lists, _ = await service.customers(
        delegate, "delegated", None, 1, 20, kind=vocabulary.LIST_UPDATE
    )
    none, _ = await service.customers(holder, "delegated", None, 1, 20)

    assert [item.nit for item in page.items] == [NIT] and linked
    assert [item.nit for item in lists.items] == [NIT]
    assert none.items == ()
    permissions = await service.permissions(delegate)
    assert [(s.code, s.name, s.valid_until) for s in permissions.delegated_sellers] == [
        ("0051", "PEREZ ANA", LAST_DAY)
    ]
    assert (await service.permissions(holder)).delegated_sellers == ()


async def test_a_list_update_by_delegation_passes_to_the_holder_too(service, sales, people) -> None:
    delegate, holder, coordinator, stranger = people

    made = await service.create_list_update(delegate, price_list_id="10U")

    update = made.quotation
    assert update.delegated_seller_codes == ("0051",)
    for who in (holder, coordinator):
        assert await _listed(service, who, vocabulary.LIST_UPDATE) == [update.id], who.email
        assert await service.can_edit(who, update), who.email
        assert (await service.editable(who, update.id)).quotation.id == update.id
    assert await _listed(service, stranger, vocabulary.LIST_UPDATE) == []

    _ended(sales, delegate)
    assert (await service.get(delegate, update.id)).quotation.id == update.id
    with pytest.raises(ForbiddenError, match="la actualización pasó a PEREZ ANA"):
        await service.editable(delegate, update.id)


async def test_own_customers_are_never_marked_as_delegated(service, sales, people) -> None:
    _, holder, *_ = people

    made = await service.create(holder, NIT, 6)

    assert made.quotation.delegated_seller_codes == ()
    assert await service.delegated_from(made.quotation) is None


def test_the_http_contract_of_a_quotation_made_by_delegation(service, sales, people) -> None:

    delegate, holder, *_ = people
    made = asyncio.run(service.create(delegate, NIT, 6))
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    caller = {"who": delegate}
    app.dependency_overrides[get_current_principal] = lambda: caller["who"]
    container = app.state.container
    with (
        container.redis.override(AllowAll()),
        container.v1_container.quotation_service.override(service),
        TestClient(app) as client,
    ):
        permissions = client.get("/api/v1/quotations/permissions").json()
        assert permissions["delegated_sellers"] == [
            {"code": "0051", "name": "PEREZ ANA", "valid_until": "2026-12-20"}
        ]
        delegated = client.get("/api/v1/quotations/customers", params={"scope": "delegated"})
        assert [item["nit"] for item in delegated.json()["items"]] == [NIT]
        groups = client.get("/api/v1/quotations/business-groups", params={"scope": "delegated"})
        assert groups.status_code == 200

        caller["who"] = holder
        [summary] = client.get("/api/v1/quotations", params={"mine": "false"}).json()["items"]
        assert (summary["salesperson_code"], summary["salesperson_name"]) == ("0051", "PEREZ ANA")
        detail = client.get(f"/api/v1/quotations/{made.quotation.id}").json()
        assert detail["delegated_from"] == [{"code": "0051", "name": "PEREZ ANA"}]
        assert detail["can_edit"] is True and detail["read_only_reason"] is None
        # «Por cliente» of the list updates shows each customer's salesperson.
        options = client.get(
            "/api/v1/quotations/customers", params={"scope": "all", "kind": "lista"}
        ).json()["items"]
        assert [(o["salesperson_code"], o["salesperson_name"]) for o in options] == [
            ("0051", "PEREZ ANA")
        ]

        caller["who"] = delegate
        _ended(sales, delegate)
        closed = client.get(f"/api/v1/quotations/{made.quotation.id}").json()
        assert closed["can_edit"] is False
        assert closed["read_only_reason"] == (
            "La delegación terminó: la cotización pasó a PEREZ ANA (0051)"
        )
    app.dependency_overrides.clear()
