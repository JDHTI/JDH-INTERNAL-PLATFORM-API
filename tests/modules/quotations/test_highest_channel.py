"""A whole NIT with branches of several channels or lists is quoted, never blocked (2026-12-24).

The highest channel among its branches decides the list and the margin: Food service, then
Market, Masivo food and Mayoristas. Which list SIESA updates is chosen when it is asked for.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from app.modules.order_validation.domain.entities import CustomerScope
from app.modules.quotations.application.service import LineChange
from app.modules.quotations.domain import rules
from tests.modules.quotations.conftest import NIT, accepted, branch, product

WHOLESALE = {"channel_code": "0150", "channel": "MAYORISTAS Y DISTRIBUIDORES"}


@pytest.fixture
def mixed(warehouse, masters, supports):
    """Two wholesale branches on 10U and one Food service branch on 001."""

    warehouse.branch_rows[NIT] = [
        branch(branch_id="001", price_list_id="10U", price_list_name="MAYORISTAS", **WHOLESALE),
        branch(branch_id="002", price_list_id="10U", price_list_name="MAYORISTAS", **WHOLESALE),
        branch(branch_id="003"),
    ]
    warehouse.existing_lists.add("10U")
    masters.catalog["2537"] = product(
        margins={"margin_list": Decimal("0.20"), "margin_wholesale": Decimal("0.13")}
    )
    # The platform's master merges the client by majority: Mayoristas.
    supports.clients[NIT] = CustomerScope(NIT, margin_field="margin_wholesale")
    supports.branch_ids[NIT] = ("001", "002", "003")
    supports.margins[NIT] = {
        "001": "margin_wholesale",
        "002": "margin_wholesale",
        "003": "margin_list",
    }
    return warehouse


def confirm(service, principal, quotation_id, version, **values):
    options = {"list_action": None, "new_list_name": None, "activation_date": None}
    return service.confirm(principal, quotation_id, version, **{**options, **values})


async def won(service, principal):
    """A quotation of the whole NIT the customer accepted."""

    detail = await service.create(principal, NIT, 12)
    priced, _ = await service.update_lines(
        principal, detail.quotation.id, 1, [LineChange("2537", Decimal(4100))]
    )
    await accepted(service, principal, detail.quotation.id, priced.quotation.version)
    return await service.get(principal, detail.quotation.id)


# ------------------------------------------------------------------ domain


def test_the_highest_channel_leads_whatever_the_majority() -> None:
    food = branch(branch_id="003")
    mass = branch(branch_id="002")
    wholesale = branch(branch_id="001", **WHOLESALE)
    margins = {
        "001": "margin_wholesale",
        "002": "margin_mass_food",
        "003": "margin_list",
    }

    assert rules.leading_branches([wholesale, mass, food], margins) == ("margin_list", [food])
    assert rules.leading_branches([wholesale, mass], margins) == ("margin_mass_food", [mass])
    assert rules.leading_branches([wholesale], margins) == ("margin_wholesale", [wholesale])


def test_an_inactive_branch_does_not_lead_and_an_unknown_one_goes_by_its_channel() -> None:
    wholesale = branch(branch_id="001", **WHOLESALE)
    closed = branch(branch_id="002", is_active=False)

    assert rules.leading_branches([wholesale, closed], {}) == ("margin_wholesale", [wholesale])
    assert rules.leading_branches([wholesale, branch(branch_id="009")], {})[0] == "margin_list"


# ------------------------------------------------------------------ quoting


async def test_food_service_gives_the_list_and_the_margin(service, advisor, mixed) -> None:
    detail = await service.create(advisor, NIT, 12)
    quotation = detail.quotation

    assert quotation.price_list_id == "001" and quotation.channel == "HOTELES Y CLUBES"
    assert {"listas_distintas", "canales_distintos"} <= set(quotation.warnings)
    assert detail.lines[0].target_margin_pct == Decimal("0.20")

    refreshed = await service.refresh(advisor, quotation.id, 1)
    assert refreshed.quotation.price_list_id == "001"
    assert refreshed.lines[0].target_margin_pct == Decimal("0.20")


async def test_a_product_added_later_keeps_the_highest_margin(
    service, advisor, mixed, masters
) -> None:
    masters.catalog["26278"] = product(
        "26278", margins={"margin_list": Decimal("0.22"), "margin_wholesale": Decimal("0.13")}
    )
    detail = await service.create(advisor, NIT, 12)

    changed, _ = await service.add_lines(advisor, detail.quotation.id, 1, ["26278"])

    added = next(line for line in changed.lines if line.sku == "26278")
    assert added.target_margin_pct == Decimal("0.22")


async def test_a_wholesale_branch_alone_keeps_its_list(service, advisor, mixed) -> None:
    detail = await service.create(advisor, NIT, 12, customer_branch_id="001")

    assert detail.quotation.price_list_id == "10U"
    assert "canales_distintos" not in detail.quotation.warnings


async def test_an_own_account_of_the_company_does_not_raise_the_channel(
    service, advisor, mixed
) -> None:
    service.policy = replace(service.policy, internal_accounts=frozenset({"0257"}))
    mixed.branch_rows[NIT][2] = branch(branch_id="003", salesperson_code="0257")

    detail = await service.create(advisor, NIT, 12)

    assert detail.quotation.price_list_id == "10U"
    assert detail.lines[0].target_margin_pct == Decimal("0.13")


async def test_several_lists_in_the_channel_take_the_highest(
    service, advisor, mixed, supports
) -> None:
    supports.margins[NIT] = {}
    mixed.branch_rows[NIT] = [
        branch(branch_id="001"),
        branch(branch_id="002"),
        branch(branch_id="003", price_list_id="C01", price_list_name="PROPIA"),
    ]
    mixed.highest_list = "C01"

    detail = await service.create(advisor, NIT, 12)

    assert detail.quotation.price_list_id == "C01"
    assert ("highest_price_list", ("001", "C01")) in mixed.calls


async def test_lists_that_share_no_product_keep_the_majority(
    service, advisor, mixed, supports
) -> None:
    supports.margins[NIT] = {}
    mixed.branch_rows[NIT] = [
        branch(branch_id="001"),
        branch(branch_id="002"),
        branch(branch_id="003", price_list_id="C01", price_list_name="PROPIA"),
    ]

    detail = await service.create(advisor, NIT, 12)

    assert detail.quotation.price_list_id == "001"


# ------------------------------------------------------------------ to the price list


async def test_the_list_to_update_is_chosen_when_asked_for(
    service, advisor, approver, mixed
) -> None:
    detail = await won(service, advisor)
    quotation = detail.quotation

    with pytest.raises(InvalidInputError, match="elige la lista") as raised:
        await confirm(service, advisor, quotation.id, quotation.version)
    assert raised.value.extra == {"code": "elige_lista", "price_lists": ["001", "10U"]}
    with pytest.raises(InvalidInputError, match="no es de las sucursales"):
        await confirm(service, advisor, quotation.id, quotation.version, price_list_id="C99")

    pending = await confirm(service, advisor, quotation.id, quotation.version, price_list_id="10u")
    assert pending.quotation.export_price_list_id == "10U"
    # What it was quoted with does not change.
    assert pending.quotation.price_list_id == "001"

    validated = await service.validate(approver, quotation.id, pending.quotation.version)
    assert validated.quotation.export_price_list_id == "10U"


async def test_a_returned_quotation_chooses_its_list_again(
    service, advisor, approver, mixed
) -> None:
    detail = await won(service, advisor)
    pending = await confirm(
        service, advisor, detail.quotation.id, detail.quotation.version, price_list_id="10U"
    )

    returned = await service.return_to_draft(
        approver, detail.quotation.id, pending.quotation.version, "Revisar"
    )

    assert returned.quotation.export_price_list_id is None


async def test_a_new_list_asks_for_no_choice(service, advisor, mixed) -> None:
    detail = await won(service, advisor)

    pending = await confirm(
        service,
        advisor,
        detail.quotation.id,
        detail.quotation.version,
        list_action="creacion",
        new_list_name="Lista nueva",
    )

    assert pending.quotation.list_action == "creacion"
    assert pending.quotation.export_price_list_id is None


async def test_one_list_never_asks_and_refuses_another(service, advisor) -> None:
    detail = await won(service, advisor)

    with pytest.raises(InvalidInputError, match="no es de las sucursales"):
        await confirm(
            service, advisor, detail.quotation.id, detail.quotation.version, price_list_id="C01"
        )
    pending = await confirm(service, advisor, detail.quotation.id, detail.quotation.version)
    assert pending.quotation.export_price_list_id is None
