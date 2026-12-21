"""Discounts and temporary activities in the order validator (BI, 2026-12-15).

A temporary activity is measured on the day the file is validated, not on the order date. A line
that carries a discount while the reference's temporary activities are not in force that day is
held as «descuento mal montado». A discount with no temporary activity in the master is the
customer's own: the margin SIESA gives already carries it.
"""

from datetime import date
from decimal import Decimal

from app.modules.order_validation.domain import rules
from app.modules.order_validation.domain.entities import LineResult, ProductInfo
from tests.modules.order_validation.conftest import agreement, line

D = Decimal
ORDER_DAY = date(2026, 12, 14)
NEXT_DAY = date(2026, 12, 15)
OPTIMAL = ProductInfo("18294", {"margin_list": D("0.19")})
# Unilever's 10 % over the list price on reference 1001 ran from the 3rd to the 14th.
ACTIVITY = agreement(
    kind="actividad_temporal",
    calc_method="pct_precio_lista",
    supplier_value=D("0.10"),
    product_sku="18294",
    valid_from=date(2026, 12, 3),
    valid_to=date(2026, 12, 14),
)


def decide(today: date, supports=(ACTIVITY,), **values) -> LineResult:
    values = {"order_date": ORDER_DAY, "margin_pct": D("0.103785"), **values}
    return rules.decide(line(**values), list(supports), None, OPTIMAL, today)


# An activity that has not started yet on the validation day.
LATER = agreement(
    kind="actividad_temporal",
    calc_method="pct_precio_lista",
    supplier_value=D("0.10"),
    product_sku="18294",
    valid_from=date(2026, 12, 20),
    valid_to=date(2026, 12, 31),
)


def test_an_activity_that_ended_leaves_a_normal_product_with_its_discount_marked() -> None:
    """BI, 2026-12-21: once the activity ended the reference is a normal product. A discount in
    the order is the customer's; the line is judged by its own margin and the discount is
    marked as coming after an expired activity."""

    discounted = line(order_date=ORDER_DAY, discount_pct=D("0.10"), margin_pct=D("0.20"))

    result = rules.decide(discounted, [ACTIVITY], None, OPTIMAL, NEXT_DAY)

    assert result.status == "listo_para_liberar"
    assert result.reason == "cumple_margen_lista"
    assert result.expired_activity is True
    assert rules.discount_source(discounted, result) == "actividad_vencida"


def test_an_ended_activity_is_not_a_support_out_of_date() -> None:
    result = decide(NEXT_DAY, discount_pct=D("0.10"))

    # Below its margin it is pending as any product without a support, never «fuera de
    # vigencia» nor «descuento mal montado».
    assert result.status == "pendiente_validacion"
    assert result.reason == "sin_acuerdo"
    assert result.support_id is None and result.expired_activity is True
    assert result.effective_margin_pct == D("0.103785")


def test_the_activity_in_force_on_the_validation_day_still_counts() -> None:
    result = decide(ORDER_DAY, discount_pct=D("0.10"))

    assert result.reason == "cumple_con_apoyo"
    assert rules.discount_source(line(discount_pct=D("0.10")), result) == "actividad_temporal"


def test_an_expired_activity_without_a_discount_holds_nothing() -> None:
    result = decide(NEXT_DAY, margin_pct=D("0.20"))

    assert result.reason == "cumple_margen_lista"
    assert rules.discount_source(line(margin_pct=D("0.20")), result) is None


def test_a_discount_without_temporary_activities_is_the_customers() -> None:
    discounted = line(discount_pct=D("0.10"), margin_pct=D("0.20"))
    result = rules.decide(discounted, [], None, OPTIMAL, NEXT_DAY)

    assert result.reason == "cumple_margen_lista"
    assert rules.discount_source(discounted, result) == "cliente"


def test_the_latest_activity_decides_when_one_is_in_force() -> None:
    newer = agreement(
        kind="actividad_temporal",
        calc_method="pct_precio_lista",
        supplier_value=D("0.10"),
        product_sku="18294",
        valid_from=date(2026, 12, 15),
        valid_to=date(2026, 12, 31),
    )

    result = decide(NEXT_DAY, supports=(ACTIVITY, newer), discount_pct=D("0.10"))

    assert result.reason == "cumple_con_apoyo"
    assert result.support_id == newer.id


def test_an_activity_of_another_reference_does_not_hold_the_line() -> None:
    other = agreement(
        kind="actividad_temporal",
        supplier_value=D("0.10"),
        product_sku="9999",
        valid_from=date(2026, 12, 3),
        valid_to=date(2026, 12, 14),
    )
    discounted = line(order_date=ORDER_DAY, discount_pct=D("0.10"), margin_pct=D("0.20"))

    result = rules.decide(discounted, [other], None, OPTIMAL, NEXT_DAY)

    assert result.reason == "cumple_margen_lista"
    assert rules.discount_source(discounted, result) == "cliente"


def test_an_activity_not_started_yet_holds_the_discounted_line() -> None:
    result = decide(NEXT_DAY, supports=(LATER,), discount_pct=D("0.10"))

    assert result.reason == "descuento_mal_montado"
    assert "rige del 20/12/2026 al 31/12/2026" in result.detail
    assert "10,00 % de descuento" in result.detail
    # Nothing recomposes the line: it counts with the file's margin.
    assert result.support_id is None and result.expired_activity is False


def test_an_ended_activity_next_to_one_not_started_still_holds_the_discount() -> None:
    result = decide(NEXT_DAY, supports=(ACTIVITY, LATER), discount_pct=D("0.10"))

    assert result.reason == "descuento_mal_montado"
    assert "rige del 20/12/2026 al 31/12/2026" in result.detail


def test_another_support_that_complies_does_not_release_a_badly_set_discount() -> None:
    tactical = agreement(supplier_value=D("0.30"), target_margin_pct=D("0.14"))

    result = decide(NEXT_DAY, supports=(LATER, tactical), discount_pct=D("0.10"))

    assert result.reason == "descuento_mal_montado"
    assert rules.discount_source(line(discount_pct=D("0.10")), result) == "mal_montado"


def test_another_support_releases_a_line_whose_activity_ended() -> None:
    tactical = agreement(supplier_value=D("0.30"), target_margin_pct=D("0.14"))

    result = decide(NEXT_DAY, supports=(ACTIVITY, tactical), discount_pct=D("0.10"))

    assert result.reason == "cumple_con_apoyo" and result.support_id == tactical.id


def test_the_order_margin_does_not_release_a_badly_set_discount() -> None:
    held = line(order_date=ORDER_DAY, discount_pct=D("0.10"), margin_pct=D("0.103785"))
    result = rules.decide(held, [LATER], None, OPTIMAL, NEXT_DAY)

    assert rules.release_basis([(held, result)], False, D("0.20")) is None


def test_the_order_margin_is_weighted_by_net_sales() -> None:
    # 100.000 gross at 10 % off is 90.000 net at 10 %; 100.000 with no discount at 20 %.
    discounted = line(discount_pct=D("0.10"), margin_pct=D("0.10"))
    plain = line(sku="2", margin_pct=D("0.20"))
    pairs = [(item, rules.decide(item, [], None, None, NEXT_DAY)) for item in (discounted, plain)]

    margin, _ = rules.order_margins(pairs)

    # (90.000 x 10 % + 100.000 x 20 %) / 190.000 = 15,2632 %, not the gross 15 %.
    assert margin == D("0.152632")
    assert rules.file_margin(pairs) == D("0.152632")


def test_a_line_without_discount_has_no_discount_source() -> None:
    plain = line()

    assert rules.discount_source(plain, rules.decide(plain, [], None, OPTIMAL, NEXT_DAY)) is None
