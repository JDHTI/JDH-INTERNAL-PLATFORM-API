"""What goes into a price list update, independent of the file format."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


def loadable_date(activation: date, today: date) -> date:
    """The activation date SIESA takes (2026-11-20): it does not load a date in the past, so
    one that already passed becomes today (Bogotá)."""

    return max(activation, today)


@dataclass(frozen=True)
class ExportRow:
    """One price of the update (sheet ``Precios`` / record ``0126``)."""

    price_list_id: str
    sku: str
    activation_date: date
    unit: str
    price: Decimal


@dataclass(frozen=True)
class ExportTaxRow:
    """One value tax of the update (sheet ``Impuestos en valor`` / record ``0127``)."""

    price_list_id: str
    sku: str
    activation_date: date
    unit: str
    tax_key: str
    amount: Decimal


@dataclass(frozen=True)
class NewPriceList:
    """The header of a list the update creates (record ``0112``)."""

    price_list_id: str
    description: str
    currency: str = "COP"


@dataclass(frozen=True)
class PriceListExport:
    """The rows of a price list update; each tax row follows the price of its SKU.

    ``new_lists`` are the lists the file creates before writing their prices.
    """

    rows: tuple[ExportRow, ...]
    taxes: tuple[ExportTaxRow, ...] = ()
    new_lists: tuple[NewPriceList, ...] = ()


def combined(exports: Sequence[PriceListExport]) -> PriceListExport:
    """Several updates as one file (2026-12-23), by list, activation date and SKU.

    ``exports`` go from the first to the last validated: a SKU repeated on the same list and
    date takes the last one's price and tax. Each price keeps its own date.
    """

    prices: dict[tuple[str, date, str], tuple[ExportRow, tuple[ExportTaxRow, ...]]] = {}
    new_lists: dict[str, NewPriceList] = {}
    for export in exports:
        for created in export.new_lists:
            new_lists.setdefault(created.price_list_id, created)
        taxes: dict[tuple[str, date, str], list[ExportTaxRow]] = {}
        for tax in export.taxes:
            taxes.setdefault((tax.price_list_id, tax.activation_date, tax.sku), []).append(tax)
        for row in export.rows:
            key = (row.price_list_id, row.activation_date, row.sku)
            prices[key] = (row, tuple(taxes.get(key, ())))
    ordered = [prices[key] for key in sorted(prices)]
    return PriceListExport(
        tuple(row for row, _ in ordered),
        tuple(tax for _, found in ordered for tax in found),
        tuple(new_lists[code] for code in sorted(new_lists)),
    )
