"""The Nivel de servicio report in Excel (2026-12-02): the KPIs of the filter, the KPIs by C.O.
and every line, as the area's «Nivel de servicio» sheet laid them out.

A month is about 190,000 lines: the workbook is written in openpyxl's write-only mode, with
number formats only on the header-less columns that need them.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.modules.service_level.domain.entities import Kpis

_BOGOTA = ZoneInfo("America/Bogota")
_HEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
_BOLD = Font(bold=True)

# The detail's columns, in the order of the repository's export.
EXPORT_COLUMNS = (
    ("C.O.", 7, None),
    ("Nombre C.O.", 16, None),
    ("Fecha pedido", 12, "dd/mm/yyyy"),
    ("Fecha cumplido", 12, "dd/mm/yyyy"),
    ("Fecha actualización", 17, "dd/mm/yyyy hh:mm"),
    ("Nro documento", 14, None),
    ("Bodega", 9, None),
    ("Cód. proveedor", 9, None),
    ("Proveedor", 32, None),
    ("Referencia", 11, None),
    ("Desc. item", 40, None),
    ("Cant. pedida", 11, "#,##0.##"),
    ("Cant. remisionada", 11, "#,##0.##"),
    ("Cant. pendiente", 11, "#,##0.##"),
    ("Valor subtotal", 14, '"$" #,##0'),
    ("Valor pendiente", 14, '"$" #,##0'),
    ("NIT cliente", 13, None),
    ("Razón social cliente", 36, None),
    ("Sucursal", 8, None),
    ("Vendedor", 30, None),
    ("Motivo", 34, None),
    ("Responsable", 16, None),
    ("Observación", 30, None),
    ("ABCD producto", 9, None),
    ("ABCD cliente", 9, None),
    ("MTS/MTO", 8, None),
)
_KPI_ROWS = (
    ("Pedidos", "orders", "orders_pending", "ns_orders"),
    ("Líneas", "lines", "lines_pending", "ns_lines"),
    ("Cantidad", "qty", "qty_pending", "ns_qty"),
    ("Valor", "value", "value_pending", "ns_value"),
)


def report_name(since: date, until: date) -> str:
    """``Nivel de servicio 01-11-2026 a 30-11-2026.xlsx``."""

    return f"Nivel de servicio {since:%d-%m-%Y} a {until:%d-%m-%Y}.xlsx"


def _plain(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(_BOGOTA).replace(tzinfo=None)
    return value


def _header(sheet, titles: Sequence[str]) -> list[WriteOnlyCell]:
    cells = []
    for title in titles:
        cell = WriteOnlyCell(sheet, title)
        cell.font = _BOLD
        cell.fill = _HEADER_FILL
        cells.append(cell)
    return cells


def _pct(sheet, value: Decimal | None) -> WriteOnlyCell:
    cell = WriteOnlyCell(sheet, None if value is None else float(value))
    cell.number_format = "0.0%"
    return cell


def report_workbook(
    since: date,
    until: date,
    kpis: Kpis,
    by_co: Sequence[tuple[str | None, str | None, Kpis]],
    rows: Iterable[tuple],
    filters_note: str | None = None,
) -> bytes:
    """The report: «Resumen» (the KPIs and the KPIs by C.O.) and «Detalle» (every line)."""

    book = Workbook(write_only=True)
    summary = book.create_sheet("Resumen")
    summary.column_dimensions["A"].width = 26
    for letter in "BCDE":
        summary.column_dimensions[letter].width = 16
    title = WriteOnlyCell(summary, "Nivel de servicio")
    title.font = Font(bold=True, size=14)
    summary.append([title])
    summary.append([f"Pedidos cumplidos del {since:%d/%m/%Y} al {until:%d/%m/%Y}"])
    if filters_note:
        summary.append([f"Filtros: {filters_note}"])
    summary.append([])
    summary.append(_header(summary, ("Indicador", "Total", "Con pendiente", "Nivel de servicio")))
    totals = kpis.totals
    for label, total, pending, level in _KPI_ROWS:
        summary.append(
            [
                label,
                _plain(getattr(totals, total)),
                _plain(getattr(totals, pending)),
                _pct(summary, getattr(kpis, level)),
            ]
        )
    total_cell = WriteOnlyCell(summary, "NS Total")
    total_cell.font = _BOLD
    summary.append([total_cell, None, None, _pct(summary, kpis.ns_total)])
    summary.append(["(Valor + Cantidad + Líneas) × 30 % + Pedidos × 10 %"])
    summary.append([])
    summary.append(
        _header(
            summary,
            ("C.O.", "Pedidos", "NS Pedidos", "NS Líneas", "NS Cantidad", "NS Valor", "NS Total"),
        )
    )
    for code, name, item in by_co:
        summary.append(
            [
                " - ".join(part for part in (code, name) if part) or "Sin C.O.",
                item.totals.orders,
                _pct(summary, item.ns_orders),
                _pct(summary, item.ns_lines),
                _pct(summary, item.ns_qty),
                _pct(summary, item.ns_value),
                _pct(summary, item.ns_total),
            ]
        )

    detail = book.create_sheet("Detalle")
    for index, (_, width, _) in enumerate(EXPORT_COLUMNS, start=1):
        detail.column_dimensions[get_column_letter(index)].width = width
    detail.freeze_panes = "A2"
    detail.append(_header(detail, [title for title, _, _ in EXPORT_COLUMNS]))
    formats = [fmt for _, _, fmt in EXPORT_COLUMNS]
    for row in rows:
        values = []
        for value, number_format in zip(row, formats, strict=True):
            value = _plain(value)
            if number_format and value is not None:
                cell = WriteOnlyCell(detail, value)
                cell.number_format = number_format
                values.append(cell)
            else:
                values.append(value)
        detail.append(values)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


__all__ = ["EXPORT_COLUMNS", "report_name", "report_workbook"]
