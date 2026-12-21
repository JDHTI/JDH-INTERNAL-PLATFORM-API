"""The figures of a row of Seguimiento de ventas (2026-12-21)."""

from __future__ import annotations

from decimal import Decimal

from app.modules.commercial_budget.domain.tracking import FIELDS, REP_FIELDS, Sums, measures
from app.modules.commercial_budget.infrastructure.tracking_source import _FIELDS

D = Decimal


def test_a_row_has_its_variation_margins_and_average() -> None:
    found = measures(
        Sums(
            net=D(1200), cost=D(900), last_year_net=D(1000), last_year_cost=D(800),
            previous=(D(900), D(0), D(600)), references=4,
        )
    )  # fmt: skip

    assert found.variation == D("0.2")
    assert found.margin == D("0.25") and found.last_year_margin == D("0.2")
    # 1,500 over the two months it sold, not over three.
    assert found.average_net == D(750) and found.average_months == 2
    assert found.references == 4


def test_a_row_without_sales_in_a_cut_has_no_ratio_there() -> None:
    new = measures(Sums(net=D(500), cost=D(400)))
    lost = measures(Sums(last_year_net=D(500), last_year_cost=D(400)))
    returned = measures(Sums(net=D(100), cost=D(50), last_year_net=D(-20)))

    assert new.variation is None and new.last_year_margin is None and new.average_months == 0
    assert lost.variation == D(-1) and lost.margin is None
    assert returned.variation is None


def test_every_field_can_be_read() -> None:
    assert set(FIELDS) == set(_FIELDS) and set(REP_FIELDS) <= set(FIELDS)
