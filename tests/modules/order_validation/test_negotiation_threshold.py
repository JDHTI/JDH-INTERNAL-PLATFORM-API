"""The negotiation threshold in the order validator (BI, 2026-12-21).

The 1 point of «Umbral de negociación» (Ajuste de criterios) releases a line at once, as the
quoter takes it: a line is ready when its margin (with its support) plus the threshold reaches
its target. It does not lower a floor JDH or the supplier fixed: JDH's authorized minimum, a
guaranteed margin, a minimum margin exception or a category exception.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.modules.order_validation.domain import rules
from app.modules.order_validation.domain.entities import LineResult, ProductInfo
from app.modules.supplier_supports.domain.pricing import GUARANTEED_METHOD
from tests.modules.order_validation.conftest import agreement, line

D = Decimal
TODAY = date(2026, 12, 21)
ONE_POINT = D("0.01")
OPTIMAL = ProductInfo("18294", {"margin_list": D("0.17")})


def decide(margin: str, supports=(), threshold: Decimal = ONE_POINT, **values) -> LineResult:
    order_line = line(order_date=TODAY, margin_pct=D(margin), **values)
    return rules.decide(order_line, list(supports), None, OPTIMAL, TODAY, negotiation=threshold)


def test_a_line_one_point_below_the_products_margin_is_ready() -> None:
    result = decide("0.168")

    assert result.status == "listo_para_liberar"
    assert result.reason == "cumple_margen_lista"
    assert "umbral de negociación 1,00 punto" in result.detail
    assert result.required_margin_pct == D("0.17")


@pytest.mark.parametrize(
    ("margin", "status"), [("0.16", "listo_para_liberar"), ("0.1599", "pendiente_validacion")]
)
def test_the_threshold_reaches_exactly_one_point(margin, status) -> None:
    assert decide(margin).status == status


def test_without_the_threshold_the_line_needs_its_whole_margin() -> None:
    result = decide("0.168", threshold=D(0))

    assert result.status == "pendiente_validacion" and result.reason == "sin_acuerdo"


def test_the_order_of_lines_within_the_threshold_is_released_at_once() -> None:
    first = line(order_date=TODAY, margin_pct=D("0.168"))
    second = line(order_date=TODAY, sku="18295", row_number=3, margin_pct=D("0.20"))
    product = {"18294": OPTIMAL, "18295": ProductInfo("18295", {"margin_list": D("0.17")})}
    pairs = [
        (item, rules.decide(item, [], None, product[item.sku], TODAY, negotiation=ONE_POINT))
        for item in (first, second)
    ]

    assert rules.release_basis(pairs, False, D(0)) == rules.RELEASE_LINES


def test_a_support_target_takes_the_threshold() -> None:
    # 15 % + 2 % of the cost × 0,85 = 16,70 %, one point under its 17 % target is 16 %.
    support = agreement(supplier_value=D("0.02"), target_margin_pct=D("0.17"))

    result = decide("0.15", supports=(support,))

    assert result.reason == "cumple_con_apoyo" and result.support_id == support.id
    assert "umbral de negociación" in result.detail
    assert decide("0.15", supports=(support,), threshold=D(0)).reason == "no_cumple_acuerdo"


@pytest.mark.parametrize(
    "fixed",
    [
        # JDH's authorized minimum with the support.
        {"supplier_value": D("0.02"), "supported_margin_pct": D("0.17")},
        # A guaranteed margin.
        {
            "calc_method": GUARANTEED_METHOD,
            "supplier_value": D("0.17"),
            "target_margin_pct": D("0.17"),
        },
    ],
)
def test_a_floor_jdh_or_the_supplier_fixed_takes_no_threshold(fixed) -> None:
    support = agreement(**fixed)

    result = decide("0.15", supports=(support,))

    assert not any("umbral de negociación" in item.detail for item in result.checks)


def test_a_minimum_margin_exception_takes_no_threshold() -> None:
    exception = agreement(calc_method="margen_minimo", min_margin_pct=D("0.17"))

    result = decide("0.165", supports=(exception,))

    # Neither the exception nor the product's margin passes with the threshold under it.
    assert result.status == "pendiente_validacion" and result.reason == "no_cumple_acuerdo"
    assert decide("0.17", supports=(exception,)).status == "listo_para_liberar"
