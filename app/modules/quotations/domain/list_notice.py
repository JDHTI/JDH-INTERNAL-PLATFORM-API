"""«Actualización de lista de precios» (2026-12-18): what a list update tells the list's
customers, as a notice. Every active SIESA reference of the update with a price, saying
whether its price changes, stays the same or is new on the list. The Excel (API) and the PDF
(UI) both follow this rule, and it can be downloaded in any status, also once the list is
loaded in SIESA.

    current price = the list's price in force when the update was built (``last_price``)
    new price     = the update's price, else the current one
    status        = ``cambia`` when the new price differs from the current one,
                    ``nueva`` when the list had no price for it, ``se_mantiene`` otherwise
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.modules.quotations.domain.entities import QuotationDetail, QuotationLine

CHANGES = "cambia"
NEW = "nueva"
KEEPS = "se_mantiene"
STATUS_LABELS = {CHANGES: "Cambia", NEW: "Nueva", KEEPS: "Se mantiene"}
# Changes first, then the new ones, then the rest.
_ORDER = {CHANGES: 0, NEW: 1, KEEPS: 2}


@dataclass(frozen=True)
class NoticeRow:
    reference: str
    description: str | None
    unit: str | None
    current_price: Decimal | None
    new_price: Decimal
    status: str
    # New against current (fraction); ``None`` without a current price or without a change.
    variation_pct: Decimal | None


@dataclass(frozen=True)
class ListNotice:
    price_list_id: str | None
    price_list_name: str | None
    activation_date: date | None
    issued: date
    rows: tuple[NoticeRow, ...]

    @property
    def changed(self) -> int:
        return sum(1 for row in self.rows if row.status == CHANGES)

    @property
    def new(self) -> int:
        return sum(1 for row in self.rows if row.status == NEW)

    @property
    def kept(self) -> int:
        return sum(1 for row in self.rows if row.status == KEEPS)


def notice_row(line: QuotationLine) -> NoticeRow | None:
    """The line as the notice shows it; ``None`` for one that does not go (inactive, a local
    product, or with no price at all)."""

    if not line.is_active or line.is_local:
        return None
    current = line.last_price
    price = line.new_price if line.new_price is not None else current
    if price is None:
        return None
    if current is None:
        status, variation = NEW, None
    elif price != current:
        status, variation = CHANGES, (price - current) / current if current else None
    else:
        status, variation = KEEPS, None
    return NoticeRow(
        reference=line.sku,
        description=line.description,
        unit=line.unit,
        current_price=current,
        new_price=price,
        status=status,
        variation_pct=variation,
    )


def list_notice(detail: QuotationDetail, issued: date) -> ListNotice:
    """The notice of a list update, issued on ``issued``."""

    quotation = detail.quotation
    rows = [row for row in map(notice_row, detail.lines) if row is not None]
    rows.sort(key=lambda row: _ORDER[row.status])
    return ListNotice(
        price_list_id=quotation.price_list_id,
        price_list_name=quotation.price_list_name,
        activation_date=quotation.activation_date,
        issued=issued,
        rows=tuple(rows),
    )


__all__ = [
    "CHANGES",
    "KEEPS",
    "NEW",
    "STATUS_LABELS",
    "ListNotice",
    "NoticeRow",
    "list_notice",
    "notice_row",
]
