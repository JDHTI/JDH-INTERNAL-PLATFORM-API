"""The supplier margins file: the margin master's «Margen Proveedor» sheet, or its template.

The sheet comes as BI keeps it: ``Proveedor`` as ``"1 - 3M COLOMBIA S.A."``, a margin per
channel as a fraction (``0.18``) or in points (``18``, ``18 %``), and ``Observación``. The
Salsamentarias column is ignored (that list was retired on 2026-11-23).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.errors import InvalidInputError
from app.modules.commercial_masters.domain.margins import normalize, parse_margin
from app.modules.margin_rules.domain.entities import SupplierMargin, supplier_code_from_label

SHEET = "Margen Proveedor"
# Margin columns: header (normalized) -> (SupplierMargin field, label).
_MARGIN_COLUMNS = {
    "margen food service": ("food", "Margen Food Service"),
    "margen mayoristas": ("mayoristas", "Margen Mayoristas"),
    "margen masivo food": ("masivo_food", "Margen Masivo Food"),
    "margen market apartado": ("market", "Margen Market Apartadó"),
}
_SUPPLIER = "proveedor"
_NOTE = "observacion"
_HEADER_SCAN = 10
_FIELDS = ("food", "mayoristas", "masivo_food", "market")


@dataclass
class SupplierFileResult:
    """What a file carried: one row per supplier code, and what could not be read."""

    rows: list[SupplierMargin] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    rows_read: int = 0


def _sheet(book: openpyxl.Workbook):
    for sheet in book.worksheets:
        if normalize(sheet.title) == normalize(SHEET):
            return sheet
    return book.worksheets[0]


def _name(label: object) -> str | None:
    text = str(label or "").strip()
    if " - " not in text:
        return None
    return text.split(" - ", 1)[1].strip() or None


def read_suppliers(filename: str, content: bytes) -> SupplierFileResult:
    """Read the supplier margins of an ``.xlsx`` file.

    Raises:
        InvalidInputError: If the file is not a workbook or has no ``Proveedor`` column.
    """

    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise InvalidInputError("El archivo debe ser un Excel (.xlsx)")
    try:
        book = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any unreadable file is the user's input
        raise InvalidInputError("No se pudo leer el archivo de Excel") from exc
    try:
        rows = list(_sheet(book).iter_rows(values_only=True))
    finally:
        book.close()
    header_index = next(
        (
            index
            for index, row in enumerate(rows[:_HEADER_SCAN])
            if any(normalize(cell) == _SUPPLIER for cell in row or ())
        ),
        None,
    )
    if header_index is None:
        raise InvalidInputError("El archivo no tiene la columna «Proveedor»")
    columns = {normalize(cell): index for index, cell in enumerate(rows[header_index]) if cell}
    supplier_at = columns[_SUPPLIER]
    margin_at = {spec: columns[name] for name, spec in _MARGIN_COLUMNS.items() if name in columns}
    note_at = columns.get(_NOTE)
    result = SupplierFileResult()
    seen: dict[str, SupplierMargin] = {}
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        cells = list(row or ())
        label = cells[supplier_at] if supplier_at < len(cells) else None
        code = supplier_code_from_label(label)
        if code is None:
            continue
        result.rows_read += 1
        values: dict[str, Decimal | None] = dict.fromkeys(_FIELDS)
        problems = []
        for (name, title), index in margin_at.items():
            cell = cells[index] if index < len(cells) else None
            try:
                _, values[name] = parse_margin(cell)
            except ValueError:
                problems.append(f"Fila {offset} ({code}): {title} no es un margen válido")
        if problems:
            result.issues.extend(problems)
            continue
        note = cells[note_at] if note_at is not None and note_at < len(cells) else None
        supplier = SupplierMargin(
            supplier_code=code,
            supplier_name=_name(label),
            note=(str(note).strip() or None) if note is not None else None,
            **values,
        )
        first = seen.get(code)
        if first is None:
            seen[code] = supplier
            result.rows.append(supplier)
        elif any(getattr(first, name) != getattr(supplier, name) for name in _FIELDS):
            result.conflicts.append(
                f"{code}: márgenes distintos en dos filas; se tomó la primera "
                f"({first.supplier_name or code})"
            )
    return result


def template(suppliers: list[SupplierMargin], names: dict[str, str]) -> bytes:
    """The template: every commercial supplier with its current margins (blank when none)."""

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = SHEET
    headers = ["Proveedor", *(label for _, label in _MARGIN_COLUMNS.values()), "Observación"]
    sheet.append(headers)
    fill = PatternFill("solid", fgColor="1F3864")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
    by_code = {item.supplier_code: item for item in suppliers}
    codes = sorted(set(names) | set(by_code), key=lambda code: (len(code), code))
    for code in codes:
        item = by_code.get(code)
        name = names.get(code) or (item.supplier_name if item else None) or ""
        margins = [getattr(item, name_) if item else None for name_ in _FIELDS]
        sheet.append(
            [
                f"{code} - {name}".strip(" -"),
                *(float(m) if m is not None else None for m in margins),
                item.note if item else None,
            ]
        )
    for index, width in enumerate((44, 20, 20, 20, 24, 50), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2, min_col=2, max_col=5):
        for cell in row:
            cell.number_format = "0.00%"
    sheet.freeze_panes = "B2"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
