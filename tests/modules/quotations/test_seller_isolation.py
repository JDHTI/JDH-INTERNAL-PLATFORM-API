"""Segmentation by branch and seller (2026-12-04, Daniel; plan agreed with the DWH team).

The unit of visibility is the branch–seller pair (``cod_vendedor`` of each branch):
- a salesperson sees a customer because one of its branches is theirs, and inside it only
  their branches: the context, the sales and the supports come from those;
- the company's own accounts (0257 SERVICIOS JDH, 0314 JDH MARKET, 0001…) never decide a
  customer's context while a commercial branch exists, and only administrators see them;
- a tie no longer goes to the lowest code (0257 won every one).
The cases are real customers (``consumo.clientes``, active branches, 2026-12-04).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.quotations.domain import rules
from app.modules.quotations.domain.entities import CustomerBranchOption, PriceListInfo
from app.modules.salespeople.domain.entities import EVERYTHING, SalesScope
from tests.modules.quotations.conftest import branch, person, sale
from tests.modules.quotations.test_sales_scope import FakeSales

INTERNAL = frozenset({"0001", "0010", "0048", "0257", "0314", "1112"})
SEVILLA = "811021097"
GOLFO = "900305257"
HEROICA = "900360261"
ONLY_HOUSE = "15516348"


def _branches(nit: str, *spec: tuple[str, str], **values):
    """Branches of ``nit`` from (branch id, seller code) pairs, same list and channel."""

    return [
        branch(branch_id=branch_id, salesperson_code=code, salesperson_name=f"V{code}", **values)
        for branch_id, code in spec
    ]


ADMIN = person("admin@jdh.com.co", admin=True)


@pytest.fixture
def sales(service) -> FakeSales:
    fake = FakeSales()
    service.sales = fake
    service.policy = replace(service.policy, internal_accounts=INTERNAL)
    # An administrator sees every customer (SalesScopeService gives them «all»).
    fake.scopes[ADMIN.email] = EVERYTHING
    return fake


@pytest.fixture
def customers(warehouse):
    warehouse.branch_rows[SEVILLA] = _branches(
        SEVILLA,
        ("001", "0493"),
        ("002", "0493"),
        ("003", "0493"),
        ("004", "0493"),
        ("007", "0314"),
        ("008", "0257"),
        ("009", "0257"),
        ("010", "0257"),
        ("011", "0257"),
        ("012", "0501"),
    )
    warehouse.branch_rows[GOLFO] = _branches(
        GOLFO, ("001", "0606"), ("002", "0257"), ("003", "0257")
    )
    warehouse.branch_rows[HEROICA] = [
        *_branches(HEROICA, ("001", "0469"), price_list_id="14S"),
        *_branches(HEROICA, ("006", "0629"), price_list_id="96L"),
    ]
    warehouse.branch_rows[ONLY_HOUSE] = _branches(ONLY_HOUSE, ("001", "0001"), ("002", "0257"))
    for nit in (SEVILLA, GOLFO, HEROICA, ONLY_HOUSE):
        warehouse.sales[nit] = [sale("2537", "4000")]
    # What each seller's branches bought.
    warehouse.sales[f"{SEVILLA}|0501"] = [sale("2537", "4100")]
    warehouse.sales[f"{SEVILLA}|0493"] = [sale("2537", "3900"), sale("26278", "2000")]
    return warehouse


def _mine(*codes: str) -> SalesScope:
    return SalesScope("mine", codes, (), codes)


# ------------------------------------------------------------------ domain


def test_the_company_accounts_never_decide_while_a_commercial_branch_exists() -> None:
    sevilla = _branches(SEVILLA, ("001", "0493"), ("008", "0257"))
    # Before: one each, the tie went to the lowest code, 0257.
    assert rules.customer_context(SEVILLA, sevilla).salesperson_code == "0493"

    golfo = _branches(GOLFO, ("001", "0606"), ("002", "0257"), ("003", "0257"))
    visible = rules.visible_branches(golfo, None, INTERNAL)
    assert [item.branch_id for item in visible] == ["001"]
    # Only company accounts: they stay, so the customer still has a context.
    house = _branches(ONLY_HOUSE, ("001", "0001"), ("002", "0257"))
    assert len(rules.visible_branches(house, None, INTERNAL)) == 2


def test_a_restricted_person_gets_only_their_branches_never_the_company_ones() -> None:
    sevilla = _branches(SEVILLA, ("001", "0493"), ("007", "0314"), ("012", "0501"))

    assert [b.branch_id for b in rules.visible_branches(sevilla, ("0501",), INTERNAL)] == ["012"]
    # A person linked to a company account does not see it either.
    assert rules.visible_branches(sevilla, ("0314",), INTERNAL) == []


def test_only_a_different_list_or_channel_asks_for_the_branch() -> None:
    same = _branches(HEROICA, ("001", "0469"), ("002", "0554"))
    assert not rules.branches_differ(same)
    assert rules.branches_differ([same[0], replace(same[1], price_list_id="96L")])
    assert rules.branches_differ([same[0], replace(same[1], channel_code="0150")])
    # Several centers keep their own rule (Nacional or the costliest center).
    assert not rules.branches_differ([same[0], replace(same[1], billing_center_code="003")])


# ------------------------------------------------------------------ quoting


async def test_an_administrator_sees_the_commercial_seller(service, sales, customers) -> None:
    sevilla = await service.create(ADMIN, SEVILLA, 12)
    golfo = await service.create(ADMIN, GOLFO, 12)

    # 0493 has four branches, 0501 one; the six of the company accounts do not vote.
    assert sevilla.quotation.salesperson_code == "0493"
    assert sevilla.quotation.seller_scope is None
    # Golfo: 0257 had the majority (two branches against one).
    assert golfo.quotation.salesperson_code == "0606"


async def test_a_salesperson_quotes_only_with_their_branches(
    service, sales, customers, advisor
) -> None:
    sales.scopes[advisor.email] = _mine("0501")

    detail = await service.create(advisor, SEVILLA, 12)

    quotation = detail.quotation
    assert quotation.salesperson_code == "0501" and quotation.seller_scope == ("0501",)
    # Only the sales of their branch 012: 4100, not 0493's 3900 nor 26278.
    assert [(line.sku, line.last_price) for line in detail.lines] == [("2537", 4100)]
    assert ("seller_scope", ("0501",)) in customers.calls


async def test_a_branch_of_another_seller_is_refused(service, sales, customers, advisor) -> None:
    sales.scopes[advisor.email] = _mine("0629")

    with pytest.raises(ForbiddenError, match="sucursal 001"):
        await service.create(advisor, HEROICA, 12, customer_branch_id="001")
    # Their own branch: on its own group list 96L, never the 14S of the others.
    own = await service.create(advisor, HEROICA, 12)
    assert own.quotation.price_list_id == "96L" and own.quotation.salesperson_code == "0629"


async def test_the_branch_selector_shows_only_their_branches(
    service, sales, masters, advisor
) -> None:
    masters.branches[HEROICA] = [
        CustomerBranchOption("001", "P", "H", "CTG", "X", "V0469", True, "0469"),
        CustomerBranchOption("006", "S6", "H", "CTG", "X", "V0629", True, "0629"),
    ]
    sales.scopes[advisor.email] = _mine("0629")

    found = await service.customer_branches(advisor, HEROICA)

    assert [item.branch_id for item in found] == ["006"]


async def test_a_customer_with_only_company_accounts_is_for_administrators(
    service, sales, customers, advisor
) -> None:
    sales.scopes[advisor.email] = _mine("0001", "0257")

    with pytest.raises(ForbiddenError, match="cartera"):
        await service.create(advisor, ONLY_HOUSE, 12)
    admin = await service.create(ADMIN, ONLY_HOUSE, 12)
    assert admin.quotation.salesperson_code in {"0001", "0257"}


async def test_the_search_never_finds_the_company_accounts_for_a_salesperson(
    service, sales, masters, advisor
) -> None:
    house = replace(masters.options[0], nit=ONLY_HOUSE, salesperson_code="0257")
    masters.options = [*masters.options, house]
    sales.scopes[advisor.email] = _mine("0051", "0257")

    page, _ = await service.customers(advisor, "all", None, 1, 20)

    assert ONLY_HOUSE not in {item.nit for item in page.items}
    assert masters.internal_asked == tuple(sorted(INTERNAL))


async def test_a_refresh_keeps_the_creators_portfolio(
    service, sales, customers, advisor, approver
) -> None:
    sales.scopes[advisor.email] = _mine("0501")
    detail = await service.create(advisor, SEVILLA, 12)
    customers.calls.clear()

    # BI refreshes it: still the branches of 0501.
    refreshed = await service.refresh(approver, detail.quotation.id, 1)

    assert refreshed.quotation.seller_scope == ("0501",)
    assert ("seller_scope", ("0501",)) in customers.calls
    assert [line.last_price for line in refreshed.lines] == [4100]


async def test_branches_with_different_lists_are_chosen_not_merged(
    service, sales, customers
) -> None:
    with pytest.raises(InvalidInputError) as raised:
        await service.create(ADMIN, HEROICA, 12)

    assert raised.value.extra == {"code": "elige_sucursal", "branches": ["001", "006"]}


# ------------------------------------------------------------------ list updates


@pytest.fixture
def lists(warehouse):
    """Lista 986, ROCK BAN BURGUER's own: branch 001 of 0494, 002 of 0612; and G51, a
    general list of 51 customers where 0494 has one."""

    rock = "80800197"
    warehouse.lists["986"] = PriceListInfo("986", "ROCK BAN", True, 2)
    warehouse.list_branch_rows["986"] = [
        branch(
            branch_id=branch_id,
            salesperson_code=code,
            price_list_id="986",
            nit=rock,
            customer_key=f"1-{rock}-{branch_id}",
        )
        for branch_id, code in (("001", "0494"), ("002", "0612"))
    ]
    warehouse.list_item_rows["986"] = warehouse.list_item_rows["10U"]
    warehouse.lists["G51"] = PriceListInfo("G51", "GENERAL DE PRUEBA", True, 51)
    warehouse.list_branch_rows["G51"] = [
        branch(salesperson_code="0494", price_list_id="G51", nit=f"9{n:08d}") for n in range(51)
    ]
    warehouse.list_item_rows["G51"] = warehouse.list_item_rows["10U"]
    return warehouse


async def test_a_salesperson_updates_their_customers_list_from_their_branches(
    service, sales, lists, advisor
) -> None:
    sales.scopes[advisor.email] = _mine("0494")

    detail = await service.create_list_update(advisor, price_list_id="986")

    assert detail.quotation.seller_scope == ("0494",)
    audience = await service.audience_of(detail.quotation)
    # The last sales come from their branch only.
    assert audience.sale_keys == ("1-80800197-001",)


async def test_a_general_list_is_only_for_bi_and_directors(service, sales, lists, advisor) -> None:
    sales.scopes[advisor.email] = _mine("0494")

    with pytest.raises(ForbiddenError, match="general"):
        await service.create_list_update(advisor, price_list_id="G51")
    with pytest.raises(ForbiddenError, match="cartera"):
        await service.create_list_update(advisor, price_list_id="10U")


async def test_the_list_search_finds_only_the_lists_of_their_branches(
    service, sales, lists, advisor
) -> None:
    async def every(q, limit=50):
        return list(lists.lists.values())

    lists.price_lists = every
    sales.scopes[advisor.email] = _mine("0612")

    found = await service.price_lists(advisor, "a")

    assert [item.code for item in found] == ["986"]
