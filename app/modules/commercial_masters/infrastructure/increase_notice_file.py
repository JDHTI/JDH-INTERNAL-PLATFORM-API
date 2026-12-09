"""The supplier increase notice («Comunicado Alza de precios proveedor»), the workbook the area
emails to tell Comercial what changes.

It follows the area's file of 2026-11-18: sheet «Comunicado», columns «Fecha de actualizacion
Sistema», «Referencia», «PROVEEDOR» (``390 - ORGANIZACION ROA FLORHUILA S.A``), «Desc. Item»,
«Variacion %», «Analisis» (SUBIO, BAJO, ESTABLE) and «Precio Nuevo» (the «Lista 1» price of the
history). The date reads ``dd/mm/aaaa`` and the variation keeps two decimals.

Since 2026-11-30 it goes out before SIESA has the new costs, to warn in time: «Fecha de
incremento» (the supplier's) and «Estado SIESA» (``Cargada en SIESA`` or ``Pendiente de
cargue``) come first, and the supplier novelties of the requests (``DESCONTINUADO`` …) follow as
rows whose «Analisis» is the supplier's observation.

It lives with the history of increases (2026-12-09): Costos writes it from the approved
requests, and the analysis of the history writes it from the increases of the references
picked there, whatever they came from (the area's workbook, a request).
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

SHEET = "Comunicado"
HEADERS = (
    "Fecha de incremento",
    "Fecha de actualizacion Sistema",
    "Estado SIESA",
    "Referencia",
    "PROVEEDOR",
    "Desc. Item",
    "Variacion %",
    "Analisis",
    "Precio Nuevo",
)
_WIDTHS = (14, 18, 20, 11, 40, 40, 11, 22, 13)
_FORMATS = (
    "dd/mm/yyyy",
    "dd/mm/yyyy",
    "General",
    "@",
    "General",
    "General",
    "0.00%",
    "General",
    '"$" #,##0',
)

LOADED = "Cargada en SIESA"
PENDING = "Pendiente de cargue"
SUPPLIER_NOVELTY = "Novedad del proveedor"
INACTIVE_REFERENCE = "Referencia inactiva en JDH"


@dataclass(frozen=True)
class NoticeRow:
    """One increase or supplier novelty of the notice."""

    increased_on: date | None
    loaded_on: date | None
    state: str
    sku: str
    supplier: str | None
    description: str | None
    variation_pct: Decimal | None
    analysis: str | None
    price: Decimal | None


def notice_name(day: date) -> str:
    """``Comunicado Alza de precios proveedor 25-11-2026.xlsx``, as the area names it."""

    return f"Comunicado Alza de precios proveedor {day:%d-%m-%Y}.xlsx"


def novelties_notice_name(day: date) -> str:
    """``Comunicado novedades proveedor 30-11-2026.xlsx``."""

    return f"Comunicado novedades proveedor {day:%d-%m-%Y}.xlsx"


def notice_workbook(rows: Sequence[NoticeRow]) -> bytes:
    """The notice: one row per increase or novelty, in the order given."""

    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(HEADERS)
    fill = PatternFill("solid", fgColor="D9E1F2")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
    for row in rows:
        sheet.append(
            (
                row.increased_on,
                row.loaded_on,
                row.state,
                row.sku,
                row.supplier,
                row.description,
                None if row.variation_pct is None else float(row.variation_pct),
                row.analysis,
                None if row.price is None else float(row.price),
            )
        )
    for line in sheet.iter_rows(min_row=2):
        for cell, number_format in zip(line, _FORMATS, strict=True):
            cell.number_format = number_format
    for index, width in enumerate(_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


__all__ = [
    "HEADERS",
    "INACTIVE_REFERENCE",
    "LOADED",
    "PENDING",
    "SHEET",
    "SUPPLIER_NOVELTY",
    "NoticeRow",
    "notice_name",
    "notice_workbook",
    "novelties_notice_name",
]
