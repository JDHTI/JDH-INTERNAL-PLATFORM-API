"""«Actualización de lista de precios» as a one-sheet workbook: the list, its activation
date and every reference with its current and new price and whether it changes. Everything
comes decided in a :class:`ListNotice`; this file only lays it out. No costs or margins."""

from __future__ import annotations

import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.modules.quotations.domain.list_notice import STATUS_LABELS, ListNotice
from app.modules.quotations.domain.offer import long_date

SHEET = "Actualizacion"
TITLE = "Actualización de lista de precios"
HEADERS = (
    "Referencia",
    "Descripción",
    "Unidad",
    "Precio anterior",
    "Precio nuevo",
    "Variación",
    "Estado",
)
_TITLE_FONT = Font(bold=True, size=16)
_BOLD = Font(bold=True)
_HEADER_FILL = PatternFill("solid", start_color="D9E1F2", end_color="D9E1F2")
_FORMATS = {"Precio anterior": "#,##0.##", "Precio nuevo": "#,##0.##", "Variación": "0.0%"}
_WIDTHS = {"Referencia": 14, "Descripción": 48, "Unidad": 9, "Estado": 13}


def _number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


class ListNoticeWorkbook:
    """Writes the notice of a list update."""

    def write(self, notice: ListNotice) -> bytes:
        book = Workbook()
        sheet = book.active
        sheet.title = SHEET
        sheet.append([TITLE])
        sheet["A1"].font = _TITLE_FONT
        sheet.append([])
        name = " - ".join(part for part in (notice.price_list_id, notice.price_list_name) if part)
        for label, value in (
            ("Lista de precios", name or None),
            ("Fecha", long_date(notice.issued)),
            (
                "Vigente desde",
                long_date(notice.activation_date) if notice.activation_date else None,
            ),
            ("Cambian", notice.changed),
            ("Nuevas", notice.new),
            ("Se mantienen", notice.kept),
        ):
            sheet.append([label, value])
            sheet.cell(sheet.max_row, 1).font = _BOLD
        sheet.append([])
        sheet.append(list(HEADERS))
        for cell in sheet[sheet.max_row]:
            cell.font = _BOLD
            cell.fill = _HEADER_FILL
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for row in notice.rows:
            sheet.append(
                [
                    row.reference,
                    row.description,
                    row.unit,
                    _number(row.current_price),
                    _number(row.new_price),
                    _number(row.variation_pct),
                    STATUS_LABELS[row.status],
                ]
            )
            current = sheet.max_row
            for column, header in enumerate(HEADERS, start=1):
                if header in _FORMATS:
                    sheet.cell(current, column).number_format = _FORMATS[header]
        for index, header in enumerate(HEADERS, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = _WIDTHS.get(header, 14)
        buffer = io.BytesIO()
        book.save(buffer)
        return buffer.getvalue()


__all__ = ["HEADERS", "TITLE", "ListNoticeWorkbook"]
