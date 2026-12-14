"""How each supplier settles its supports in the order validator (BI, 2026-12-14).

Unilever, Familia and Kimberly (Ajuste de criterios) count the whole support, discount or not.
Any other supplier counts only the discount the order carries, up to the support, and never
past the product's optimal margin.
"""

from datetime import date
from decimal import Decimal

from app.modules.order_validation.domain import rules
from app.modules.order_validation.domain.entities import LineResult, ProductInfo
from tests.modules.order_validation.conftest import agreement, line

TODAY = date(2026, 12, 14)
D = Decimal
OPTIMAL = ProductInfo("18294", {"margin_list": D("0.20")})
# 5 % of the cost with a 14 % target: on a line at 10 % margin the whole support is
# 5 % x 90 % = 4,5 % of the net price.
SUPPORT = agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14"))


def decide(full_support: bool, support=SUPPORT, **values) -> LineResult:
    return rules.decide(line(**values), [support], None, OPTIMAL, TODAY, full_support=full_support)


def test_a_full_value_supplier_counts_the_whole_support_without_discount() -> None:
    result = decide(True)

    assert result.reason == "cumple_con_apoyo"
    assert result.effective_margin_pct == D("0.145000")


def test_another_supplier_without_the_discount_gets_nothing() -> None:
    result = decide(False)

    assert result.status == "pendiente_validacion"
    assert result.effective_margin_pct == D("0.100000")
    assert "no trae el descuento" in result.detail
    assert result.checks[0].no_effect is True


def test_another_supplier_counts_the_discount_the_order_carries() -> None:
    # 2 % off the gross price is 2 / 98 of the net price: 10 % + 2,0408 % = 12,0408 %.
    partial = decide(False, discount_pct=D("0.02"))

    assert partial.effective_margin_pct == D("0.120408")
    assert partial.reason == "no_cumple_acuerdo"
    assert "trae 2,00 % de descuento" in partial.detail


def test_a_discount_over_the_support_counts_only_the_support() -> None:
    # 10 % off is 11,1 % of the net price, more than the 4,5 % support.
    result = decide(False, discount_pct=D("0.10"))

    assert result.reason == "cumple_con_apoyo"
    assert result.effective_margin_pct == D("0.145000")


def test_the_supplier_never_pays_past_the_optimal_margin() -> None:
    # 15 % of the cost is 13,5 % of the net price: 23,5 % would pass the 20 % optimal.
    big = agreement(supplier_value=D("0.15"), target_margin_pct=D("0.14"))

    capped = decide(False, support=big, discount_pct=D("0.20"))
    full = decide(True, support=big, discount_pct=D("0.20"))

    assert capped.effective_margin_pct == D("0.200000")
    assert "hasta el margen óptimo 20,00 %" in capped.detail
    # The full-value suppliers are not capped.
    assert full.effective_margin_pct == D("0.235000")


TEMPORARY = agreement(
    kind="actividad_temporal", supplier_value=D("0.05"), target_margin_pct=D("0.14")
)


def test_a_temporary_activity_needs_its_discount_even_for_full_value_suppliers() -> None:
    without = decide(True, support=TEMPORARY)
    partial = decide(True, support=TEMPORARY, discount_pct=D("0.02"))
    whole = decide(True, support=TEMPORARY, discount_pct=D("0.10"))

    assert without.effective_margin_pct == D("0.100000")
    assert "no trae el descuento de la actividad temporal" in without.detail
    assert without.checks[0].no_effect is True
    # 2 % off: 10 % + 2 / 98 = 12,0408 %.
    assert partial.effective_margin_pct == D("0.120408")
    assert "actividad temporal; el pedido trae 2,00 %" in partial.detail
    # A discount over the activity's value counts only the activity.
    assert whole.effective_margin_pct == D("0.145000")


def test_a_temporary_activity_of_another_supplier_is_capped_at_the_optimal() -> None:
    big = agreement(
        kind="actividad_temporal", supplier_value=D("0.15"), target_margin_pct=D("0.14")
    )

    capped = decide(False, support=big, discount_pct=D("0.20"))
    full = decide(True, support=big, discount_pct=D("0.20"))

    assert capped.effective_margin_pct == D("0.200000")
    # A full-value supplier is not capped, but still needs the discount.
    assert full.effective_margin_pct == D("0.235000")


def test_recognized_support_keeps_a_margin_already_over_the_optimal() -> None:
    recognized, why = rules.recognized_support(
        D("0.05"), line(discount_pct=D("0.10")), D("0.25"), D("0.20"), False
    )

    assert recognized == 0 and why is not None


def test_the_order_shows_the_file_margin_next_to_the_recomposed_one() -> None:
    first = line(unit_price=D("100000"), quantity=D("1"), margin_pct=D("0.10"))
    second = line(sku="2", unit_price=D("300000"), quantity=D("1"), margin_pct=D("0.20"))
    supported = rules.decide(first, [SUPPORT], None, OPTIMAL, TODAY)
    plain = rules.decide(second, [], None, OPTIMAL, TODAY)
    pairs = [(first, supported), (second, plain)]

    margin, _ = rules.order_margins(pairs)

    # SIESA: (10 % x 100.000 + 20 % x 300.000) / 400.000 = 17,5 %.
    assert rules.file_margin(pairs) == D("0.175000")
    # Recomposed: the first line at 14,5 % with its support.
    assert margin == D("0.186250")
