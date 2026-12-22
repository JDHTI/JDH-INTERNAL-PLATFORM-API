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


def test_another_supplier_counts_the_support_by_price_not_by_discount() -> None:
    # BI, 2026-12-15: the price tells. Cost 1, list 1,25 (20 % optimal), negotiated 1,20; sold
    # at 1,1111 (10 % margin): the customer got it all, with or without the discount field.
    without = decide(False)
    with_field = decide(False, discount_pct=D("0.02"))

    assert without.reason == "cumple_con_apoyo"
    assert without.effective_margin_pct == D("0.145000")
    assert with_field.effective_margin_pct == D("0.145000")


def test_a_percent_support_counts_the_points_the_customer_got() -> None:
    # 30 % over the list price (1,25): negotiated at 0,875 of the cost. Sold at 0,90 the
    # customer got 28 %: the supplier pays 28 %, not 30 %.
    thirty = agreement(
        calc_method="pct_precio_lista", supplier_value=D("0.30"), dwh_unit_cost=D("100")
    )

    result = decide(False, support=thirty, margin_pct=D("-0.111111"))

    assert "el cliente recibió 28,00 % de 30,00 %" in result.detail
    assert result.effective_margin_pct == D("0.277778")
    # A full-value supplier pays the 30 % whatever the price: 0,375 x 1,1111 = 41,67 points.
    assert decide(True, support=thirty, margin_pct=D("-0.111111")).effective_margin_pct == D(
        "0.305556"
    )


def test_a_money_support_is_lost_above_the_negotiated_price() -> None:
    # Net cost 90 on a cost of 100 with JDH's 10 % minimum. The negotiated price is the
    # suggested supported price (2026-12-17): list 125 (20 % optimal) − 10 = 115. JDH's minimum
    # is only the margin floor: at the cost (100) the line reaches 10 % with the support.
    net = agreement(
        calc_method="costo_neto",
        supplier_value=D("90"),
        reference_cost=D("100"),
        supported_margin_pct=D("0.10"),
    )

    at_minimum = decide(False, support=net, margin_pct=D("0"))
    between = decide(False, support=net, margin_pct=D("0.10"))
    above = decide(False, support=net, margin_pct=D("0.15"))

    assert at_minimum.reason == "cumple_con_apoyo"
    assert at_minimum.effective_margin_pct == D("0.100000")
    # Sold at 111,11, between the minimum and 115: the customer got the support.
    assert between.reason == "cumple_con_apoyo"
    assert between.effective_margin_pct == D("0.190000")
    # Sold at 117,65, over 115: the support of the item is lost.
    assert above.checks[0].no_effect is True
    assert "se pierde el apoyo" in above.checks[0].detail
    assert above.effective_margin_pct == D("0.150000")
    # The full-value suppliers keep it.
    assert decide(True, support=net, margin_pct=D("0.15")).effective_margin_pct == D("0.235000")


def test_15118_diversey_between_the_minimum_and_the_suggested_supported_price() -> None:
    """PV-02635475 (2026-12-17): $9.654,61 per unit on the list price with JDH's 17 %; cost
    $47.812,49, Food Service 18 %: list $58.307,91, suggested supported price $48.653,30,
    minimum $45.973,35. Sold at $48.421 (1,65 % margin): the customer got the support."""

    diversey = agreement(
        calc_method="valor_precio_lista",
        supplier_value=D("9654.61"),
        dwh_unit_cost=D("47812.49"),
        supported_margin_pct=D("0.17"),
    )
    food = ProductInfo("15118", {"margin_list": D("0.18")})

    result = rules.decide(
        line(sku="15118", unit_price=D("48421"), quantity=D("2"), margin_pct=D("0.016511")),
        [diversey],
        None,
        food,
        TODAY,
        full_support=False,
    )

    assert result.reason == "cumple_con_apoyo"
    assert result.effective_margin_pct > D("0.21")
    # Over the suggested supported price ($48.653,30) the support is lost.
    over = rules.decide(
        line(sku="15118", unit_price=D("49500"), quantity=D("2"), margin_pct=D("0.0379")),
        [diversey],
        None,
        food,
        TODAY,
        full_support=False,
    )
    assert over.reason == "no_cumple_acuerdo" and over.checks[0].no_effect is True


def test_a_line_sold_less_than_a_peso_below_the_supported_price_meets_it() -> None:
    # PV-02633539, 13953 (McCain): 24 % on the cost with a 16,9067 % minimum. Supported price
    # $27.467,22; sold at $27.467 without discount.
    mccain = agreement(supplier_value=D("0.24"), supported_margin_pct=D("0.169067"))

    result = decide(
        False, support=mccain, unit_price=D("27467"), quantity=D("12"), margin_pct=D("-0.093344")
    )

    assert result.reason == "cumple_con_apoyo"
    assert result.effective_margin_pct == D("0.169059")


def test_1419_a_supported_cost_is_the_suppliers_pesos_not_a_share_of_another_cost() -> None:
    """PV-00004043 (2026-12-22): $237.418 per box of 6 is $39.569,67 per unit. The support's DWH
    cost carries the family's cost increase (52.582 x 1,004) and the order's does not: sold at
    $47.674 the margin is 1 - 39.569,67 / 47.674 = 17,00 %, as the supports master shows, and
    not the 17,33 % of applying the DWH proportion to the order's cost."""

    familia = agreement(
        calc_method="costo_neto",
        supplier_value=D("237418"),
        value_unit="caja",
        pack_factor=D("6"),
        dwh_unit_cost=D("52792.328"),
        supported_margin_pct=D("0.17"),
    )

    result = decide(
        True, support=familia, sku="1419", unit_price=D("47674"), margin_pct=D("-0.102945")
    )

    assert result.reason == "cumple_con_apoyo"
    assert result.effective_margin_pct == D("0.169995")


def test_a_supported_cost_no_longer_releases_a_line_under_its_target() -> None:
    # Cost 1.000 in the order and 1.004 in the DWH, supported at 900: sold at 1.080 the margin
    # with the support is 16,67 %. The proportion of the DWH cost gave 17,00 %.
    support = agreement(
        calc_method="costo_neto",
        supplier_value=D("900"),
        dwh_unit_cost=D("1004"),
        supported_margin_pct=D("0.17"),
    )

    result = decide(True, support=support, unit_price=D("1080"), margin_pct=D("0.074074"))

    assert result.reason == "no_cumple_acuerdo"
    assert result.effective_margin_pct == D("0.166667")


def test_money_per_unit_adds_its_pesos_over_the_net_price() -> None:
    # $100 per unit on a net price of 1.000 (1.250 less 20 %) are 10 points, whatever the DWH
    # cost is.
    for method in ("valor_unidad", "valor_precio_lista"):
        support = agreement(
            calc_method=method,
            supplier_value=D("100"),
            dwh_unit_cost=D("950"),
            target_margin_pct=D("0.15"),
        )

        result = decide(
            True,
            support=support,
            unit_price=D("1250"),
            discount_pct=D("0.20"),
            margin_pct=D("0.10"),
        )

        assert result.effective_margin_pct == D("0.200000")


def test_the_negotiated_price_of_a_money_support_is_the_one_of_the_supports_master() -> None:
    # Cost 1.000 in the order and 1.004 in the DWH, $100 per unit and 20 % optimal: the supports
    # master suggests 1.004 / 0,80 - 100 = 1.155. Sold at 1.153 the customer got the support,
    # although the order's own cost would put that price at 1.150.
    support = agreement(
        calc_method="valor_precio_lista",
        supplier_value=D("100"),
        dwh_unit_cost=D("1004"),
        target_margin_pct=D("0.17"),
    )

    kept = decide(False, support=support, unit_price=D("1153"), margin_pct=D("0.132697"))
    lost = decide(False, support=support, unit_price=D("1160"), margin_pct=D("0.137931"))

    assert kept.reason == "cumple_con_apoyo"
    assert kept.effective_margin_pct == D("0.219427")
    assert lost.checks[0].no_effect is True


def test_an_order_in_another_unit_keeps_the_proportion_of_the_support() -> None:
    # The order is per box of 6 (cost 5.400) and the support per unit (cost 900 to 810): its
    # pesos are not comparable, the 10 % of the cost is.
    support = agreement(
        calc_method="costo_neto",
        supplier_value=D("810"),
        dwh_unit_cost=D("900"),
        target_margin_pct=D("0.15"),
    )

    result = decide(True, support=support, unit_price=D("6000"), margin_pct=D("0.10"))

    assert result.effective_margin_pct == D("0.190000")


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
