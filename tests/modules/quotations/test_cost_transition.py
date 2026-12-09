"""A price goes down once, when the old dearer lot is sold (2026-12-04; rule of 2026-12-09).

SKU 1642 (Saltín Noel): bought at 5,088 until August 2026, at 2,700 since. Pricing at each
step of the inventory's average cost cut the Centro list six times in two months. Daniel,
2026-12-09: the price is held only while the inventory cost is over the quotation (more than
2 %); the latest price increase no longer holds it.
"""

from decimal import Decimal

from app.modules.quotations.domain import pricing
from app.modules.quotations.domain.entities import QuotationPolicy
from tests.modules.quotations import test_rules
from tests.modules.quotations.conftest import NIT, cost, sale
from tests.modules.quotations.test_rules import build

D = Decimal
TOLERANCE = D("0.02")


def test_only_an_inventory_over_the_quotation_is_an_old_lot() -> None:
    assert pricing.dearer_old_lot(D("5088"), D("2700"), TOLERANCE)
    assert pricing.dearer_old_lot(D("2755"), D("2700"), TOLERANCE)  # 2.04 %
    assert not pricing.dearer_old_lot(D("2754"), D("2700"), TOLERANCE)  # exactly 2 %
    assert not pricing.dearer_old_lot(D("2731"), D("2700"), TOLERANCE)  # 1.1 %
    # A quotation over the inventory is a cost going up: nothing to wait for.
    assert not pricing.dearer_old_lot(D("2700"), D("3000"), TOLERANCE)


def test_without_an_inventory_cost_or_a_quotation_there_is_no_lot_to_wait_for() -> None:
    assert not pricing.dearer_old_lot(None, D("2700"), TOLERANCE)
    assert not pricing.dearer_old_lot(D("5088"), None, TOLERANCE)
    assert not pricing.dearer_old_lot(D("1"), D("2700"), TOLERANCE)  # a placeholder
    assert not pricing.dearer_old_lot(D("5088"), D("1"), TOLERANCE)


def test_an_old_dearer_lot_keeps_the_current_price() -> None:
    # Barranquilla: 95 units at 5,088, the quotation at 2,700.
    line = build(
        cost=cost(inventory="5088", quote="2700"),
        sale=sale(price="7000"),
        latest_increase=D("2700"),
    )

    # The optimal price at the cost in force would be 5088 / 0.8 = 6360: held at 7000.
    assert line.cost_transition and line.optimal_price == D("7000")
    # The latest increase is still shown (the popover).
    assert line.latest_increase_cost == D("2700.0000")
    # The cost and the floor are still those of the inventory: nothing else changes.
    assert line.cost == D("5088.0000") and line.cost_source == "inventario"
    assert line.min_price == D("6282")  # ceil(5088 / 0.81)


def test_once_the_lot_is_sold_the_price_goes_down_at_once() -> None:
    # Centro today: the inventory at 2,731, the quotation at 2,700.
    line = build(
        cost=cost(inventory="2731", quote="2700"),
        sale=sale(price="6230"),
        latest_increase=D("2700"),
    )

    assert not line.cost_transition
    assert line.optimal_price == D("3414")  # ceil(2731 / 0.8)


def test_the_latest_increase_no_longer_holds_a_price() -> None:
    # Quotation = inventory, and an old increase (or one carrying the liquor tax) apart:
    # until 2026-12-09 this was held; now the price goes down.
    for latest in (D("2500"), D("5088")):
        line = build(
            cost=cost(inventory="2700", quote="2700"),
            sale=sale(price="4000"),
            latest_increase=latest,
        )

        assert not line.cost_transition and line.optimal_price == D("3375")
        assert line.latest_increase_cost == latest.quantize(D("0.0001"))


def test_a_rise_is_never_held() -> None:
    line = build(cost=cost(inventory="5088", quote="2700"), sale=sale(price="5000"))

    # 6360 over the current 5000: the suggestion goes up as before.
    assert not line.cost_transition and line.optimal_price == D("6360")


def test_a_line_without_a_current_price_is_priced_from_scratch() -> None:
    line = build(cost=cost(inventory="5088", quote="2700"), sale=None)

    assert not line.cost_transition and line.optimal_price == D("6360")


def test_without_a_quotation_nothing_is_held() -> None:
    line = build(cost=cost(inventory="5088", quote=None), sale=sale(price="7000"))

    assert not line.cost_transition and line.optimal_price == D("6360")


def test_the_tolerance_comes_from_the_policy() -> None:
    loose = QuotationPolicy(D("0.01"), cost_convergence=D("0.10"))
    original = test_rules.POLICY
    test_rules.POLICY = loose
    try:
        line = build(
            cost=cost(inventory="2900", quote="2700"),
            sale=sale(price="6230"),
        )
    finally:
        test_rules.POLICY = original

    # 7.4 % over is inside 10 %: the price goes down.
    assert not line.cost_transition and line.optimal_price == D("3625")


async def test_the_quoter_holds_while_the_inventory_is_over_the_quotation(
    service, advisor, warehouse, masters
) -> None:
    """The same rule in every module."""

    warehouse.cost_rows["2537"] = cost("2537", inventory="3000", quote="2700")
    masters.latest_costs = {"2537": D("2700")}

    held = {line.sku: line for line in (await service.create(advisor, NIT, 12)).lines}["2537"]

    assert held.cost_transition and held.optimal_price == held.last_price == D("4000")
    assert held.latest_increase_cost == D("2700.0000")

    warehouse.cost_rows["2537"] = cost("2537", inventory="2740", quote="2700")
    settled = {line.sku: line for line in (await service.create(advisor, NIT, 12)).lines}["2537"]

    assert not settled.cost_transition and settled.optimal_price < D("4000")
