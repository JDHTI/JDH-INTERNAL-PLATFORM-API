"""The increase notice written from the analysis of the history (2026-12-09).

Many increases do not come in a supplier's «MAESTRA»: the area types them in its workbook, or
they show up some other way. So the analysis of the history writes the same «Comunicado Alza
de precios» for the references picked there, whatever their rows came from:

- **Which rows:** of each reference, its **latest increase in the period** (by increase date,
  then notification date and order), one per regional: a reference with a national cost and
  one for Antioquia tells both. Rows after the period or without an increase date are left
  out. With an operation center or installation, only the rows that hold there (the service
  passes them already scoped).
- **Variation:** the row's new cost against its old cost on the same basis (without the
  healthy-food tax; with it when the other pair is missing), else the row's ``Variacion %``,
  as the analysis reads a row.
- **Price:** the «Lista 1» price the row keeps; when it has none (most workbook rows), its new
  cost at the reference's «Lista 1» margin. With the quoter's 0,4 % asked for, every price is
  worked out again with it (:func:`suggested_price`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal

from app.modules.commercial_masters.domain.price_increases import (
    DOWN,
    FLAT,
    UP,
    ExportRow,
    PriceIncreaseValues,
    regional_key,
    suggested_price,
)

# What «Analisis» says of a row, as the area's notice has it.
CHANGE_LABELS = {UP: "SUBIO", DOWN: "BAJO", FLAT: "ESTABLE"}
# The most references a notice or a SIESA load from the analysis takes at once.
MAX_REFERENCES = 2000
_ONE = Decimal(1)


def _positive(value: Decimal | None) -> Decimal | None:
    return value if value is not None and value > _ONE else None


def row_change(values: PriceIncreaseValues) -> Decimal | None:
    """The row's change as a fraction: new against old cost on the same basis, else the
    row's ``Variacion %``."""

    for old, new in (
        (values.old_cost, values.new_cost),
        (values.old_cost_with_tax, values.new_cost_with_tax),
    ):
        if _positive(old) and new is not None:
            return new / old - _ONE
    return values.variation_pct


def row_label(values: PriceIncreaseValues) -> str | None:
    """«Analisis» of a row: its state, else the sign of its change (SUBIO, BAJO, ESTABLE)."""

    status = values.status
    if status is None:
        change = row_change(values)
        if change is not None:
            status = UP if change > 0 else DOWN if change < 0 else FLAT
    return CHANGE_LABELS.get(status or "")


def latest_by_regional(
    rows: Iterable[ExportRow], since: date | None, until: date | None
) -> list[ExportRow]:
    """Of each reference and regional, its latest increase of the period, by supplier and
    reference."""

    latest: dict[tuple[str, str | None], ExportRow] = {}
    for row in rows:
        day = row.values.increased_on
        if day is None or (since and day < since) or (until and day > until):
            continue
        key = (row.values.sku, regional_key(row.values.regional))
        current = latest.get(key)
        if current is None or _order(row) > _order(current):
            latest[key] = row
    return sorted(
        latest.values(),
        key=lambda row: (
            row.supplier_name or "",
            row.values.sku,
            regional_key(row.values.regional) or "",
        ),
    )


def _order(row: ExportRow) -> tuple[date, date, int]:
    values = row.values
    return (values.increased_on or date.min, values.notified_on or date.min, values.occurrence)


def notice_price(
    values: PriceIncreaseValues,
    margins: Mapping[str, Decimal | None],
    increment: Decimal | None,
) -> Decimal | None:
    """The row's «Precio Nuevo»: the kept price, else its new cost at the «Lista 1» margin;
    with ``increment``, always worked out again with it."""

    if increment is None and values.price is not None:
        return values.price
    margin = values.margin_pct
    if margin is None or not 0 <= margin < 1:
        # The workbook's margin is typed by hand: missing or in points, take the master's.
        margin = margins.get(values.sku)
    return suggested_price(values.effective_new_cost, margin, increment or Decimal(0))


__all__ = [
    "CHANGE_LABELS",
    "MAX_REFERENCES",
    "latest_by_regional",
    "notice_price",
    "row_change",
    "row_label",
]
