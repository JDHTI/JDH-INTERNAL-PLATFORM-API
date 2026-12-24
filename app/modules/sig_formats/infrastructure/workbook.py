"""The binding of each format to its original Excel sheet: read the history, print an inspection.

One binding per format code knows where the sheet keeps each value. Labels are looked for at
the cell of the published template first and then anywhere in the sheet, and item rows are
recognized by their number or a fuzzy match of their text, so a workbook of an earlier version,
with a row more or a label moved, still reads.

Reading turns every sheet of the format in a workbook into inspections (a weekly sheet of
P.26.F.04 gives one per week; one of P.26.F.05, one per day and shift). Writing fills the
template with one inspection, the way the SIG prints it.
"""

from __future__ import annotations

import re
import unicodedata
import warnings
from calendar import monthrange
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.core.errors import InvalidInputError
from app.modules.sig_formats.domain.definition import Definition, SectionSpec, scale_value
from app.modules.sig_formats.domain.entities import Inspection
from app.modules.sig_formats.domain.ports import ParsedInspection, ParsedWorkbook

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"

_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
_MONTH_NAMES = {number: name.upper() for name, number in _MONTHS.items() if name != "setiembre"}
_TICKS = "✓✔√☑"
_MARKS = {"x", "si", "s", "ok", "1", "v", "true", "cumple", "c"}
_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y", "%Y/%m/%d", "%d.%m.%Y")


# --- Text and value helpers ---


def norm(value: Any) -> str:
    """Lowercase text without accents, punctuation at the ends or repeated spaces."""

    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    text = " ".join(text.replace("_", " ").split()).casefold()
    return text.strip(" :.-*")


def _alnum(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", norm(value))


def similar(a: Any, b: Any) -> float:
    return SequenceMatcher(None, norm(a)[:70], norm(b)[:70]).ratio()


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip(" _\n\t"))


def text(value: Any) -> str | None:
    if blank(value):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).replace("_", " ").split()) or None


def marked(value: Any) -> bool:
    """Whether a box of the sheet is ticked (an X, a 1, «sí», ✓)."""

    if isinstance(value, str) and any(tick in value for tick in _TICKS):
        return True
    return not blank(value) and _alnum(value) not in ("0", "no", "")


def parse_date(value: Any, year_hint: int | None = None) -> date | None:
    """A date out of a cell: a real date, ``dd/mm/aaaa`` and similar, or «5 de marzo de 2025»."""

    if blank(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip().strip("_ ")
    found = re.search(r"\d{1,4}[/\-.]\d{1,2}[/\-.]\d{1,4}", raw)
    if found:
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(found.group(0), fmt).date()
            except ValueError:
                continue
    words = norm(raw)
    match = re.search(r"(\d{1,2})\s*(?:de\s+)?([a-z]+)\s*(?:de\s+|del\s+)?(\d{4})?", words)
    if match and match.group(2) in _MONTHS:
        year = int(match.group(3)) if match.group(3) else year_hint
        if year:
            try:
                return date(year, _MONTHS[match.group(2)], int(match.group(1)))
            except ValueError:
                return None
    return None


def parse_month(value: Any, year_hint: int | None = None) -> str | None:
    """``AAAA-MM`` out of a cell: a date, «marzo 2025», «03/2025» or «2025-03»."""

    if blank(value):
        return None
    if isinstance(value, (datetime, date)):
        return f"{value.year:04d}-{value.month:02d}"
    words = norm(value)
    numeric = re.search(r"\b(\d{4})[/\-.](\d{1,2})\b", words) or re.search(
        r"\b(\d{1,2})[/\-.](\d{4})\b", words
    )
    if numeric:
        first, second = numeric.groups()
        year, month = (int(first), int(second)) if len(first) == 4 else (int(second), int(first))
        if 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    for name, number in _MONTHS.items():
        if re.search(rf"\b{name}\b", words):
            year_match = re.search(r"\b(\d{4})\b", words)
            year = int(year_match.group(1)) if year_match else year_hint
            return f"{year:04d}-{number:02d}" if year else None
    return None


def month_start(month: str | None) -> date | None:
    if not month:
        return None
    year, number = month.split("-")
    return date(int(year), int(number), 1)


def month_name(month: str | None, year: bool = True) -> str | None:
    """``AAAA-MM`` as the sheets write it: «MARZO 2025», or only «MARZO»."""

    start = month_start(month)
    if start is None:
        return None
    name = _MONTH_NAMES[start.month]
    return f"{name} {start.year}" if year else name


def number(value: Any) -> float | None:
    if blank(value):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    found = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    return float(found.group(0).replace(",", ".")) if found else None


def choice(definition: Definition, scale: str, value: Any) -> str | None:
    """The scale value a cell holds (``B``, ``n/a``, «Bueno», ``1``), or ``None``."""

    if blank(value):
        return None
    options = definition.scales[scale]
    found = scale_value(options, text(value))
    if found:
        return found
    key = _alnum(value)
    for option in options:
        if key in (_alnum(option.value), _alnum(option.label)):
            return option.value
    aliases = {
        "na": "na",
        "noaplica": "na",
        "nc": "bad",
        "nocumple": "bad",
        "si": "ok",
        "no": "bad",
    }
    tone = aliases.get(key)
    if tone:
        return next((option.value for option in options if option.tone == tone), None)
    return None


# --- Sheet helpers ---


def top_left(ws: Worksheet, row: int, column: int) -> Cell:
    """The cell that holds the value at (row, column): the corner of its merged range."""

    cell = ws.cell(row=row, column=column)
    if isinstance(cell, MergedCell):
        for merged in ws.merged_cells.ranges:
            if cell.coordinate in merged:
                return ws.cell(row=merged.min_row, column=merged.min_col)
    return cell


def value_at(ws: Worksheet, row: int, column: int | str) -> Any:
    col = column_index_from_string(column) if isinstance(column, str) else column
    return top_left(ws, row, col).value


def put(ws: Worksheet, row: int, column: int | str, value: Any) -> None:
    col = column_index_from_string(column) if isinstance(column, str) else column
    cell = top_left(ws, row, col)
    if isinstance(value, date) and not isinstance(value, datetime):
        cell.value = value
        cell.number_format = "DD/MM/YYYY"
    else:
        cell.value = value


def _merged_end(ws: Worksheet, cell: Cell) -> int:
    for merged in ws.merged_cells.ranges:
        if cell.coordinate in merged:
            return merged.max_col
    return cell.column


def find_label(
    ws: Worksheet, label: str, near: str | None = None, min_row: int = 1, max_row: int | None = None
) -> Cell | None:
    """The cell whose text starts with ``label``: at ``near`` when it is there, else anywhere."""

    wanted = norm(label)
    # A short label («Al:», «AREA») must be the whole cell: «Alarma de reversa» is no «Al».
    short = len(wanted) <= 5

    def matches(value: Any) -> bool:
        if not isinstance(value, str):
            return False
        folded = norm(value)
        if short:
            return folded == wanted or folded.split(":", 1)[0].strip() == wanted
        return folded.startswith(wanted)

    if near and matches(ws[near].value):
        return ws[near]
    for row in ws.iter_rows(min_row=min_row, max_row=max_row or ws.max_row):
        for cell in row:
            if matches(cell.value):
                return cell
    return None


@dataclass(frozen=True)
class Label:
    """A value of the sheet next to its label (``FECHA DE LA INSPECCIÓN :`` → the date)."""

    text: str
    near: str
    # Read the value written after the label in its own cell only (a footer line).
    inline: bool = False


def read_label(ws: Worksheet, label: Label, stops: Sequence[str] = (), min_row: int = 1) -> Any:
    """The value of a label: after the label in its own cell, or the next filled cell."""

    cell = find_label(ws, label.text, label.near, min_row=min_row)
    if cell is None:
        return None
    own = str(cell.value)
    rest = own.split(":", 1)[1] if ":" in own else own[len(label.text) :]
    if not blank(rest) and norm(rest):
        return rest.strip(" _")
    if label.inline:
        return None
    folded = [norm(stop) for stop in stops]
    for column in range(_merged_end(ws, cell) + 1, ws.max_column + 1):
        value = ws.cell(row=cell.row, column=column).value
        if blank(value):
            continue
        if isinstance(value, str) and (
            value.rstrip(" _").endswith(":") or any(_is_label(value, stop) for stop in folded)
        ):
            return None
        return value
    return None


def _is_label(value: str, stop: str) -> bool:
    """Whether a cell is the label ``stop`` («Marca:», «Ubicación»), not a value that starts
    with the same word («Marca Toyota»)."""

    if norm(value) == stop or value.rstrip(" _").endswith(":"):
        return True
    return ":" in value and norm(value.split(":", 1)[0]).startswith(stop)


def _value_column(ws: Worksheet, cell: Cell) -> int | None:
    """Where the sheet expects the value of a label: the first merged box to its right before
    the next text, else the cell right after it; ``None`` when there is no free cell."""

    first = _merged_end(ws, cell) + 1
    if first > ws.max_column:
        return None
    starts = {(merged.min_row, merged.min_col) for merged in ws.merged_cells.ranges}
    for column in range(first, ws.max_column + 1):
        here = ws.cell(row=cell.row, column=column)
        if not isinstance(here, MergedCell) and not blank(here.value):
            break
        if (cell.row, column) in starts:
            return column
    return first if blank(top_left(ws, cell.row, first).value) else None


def write_label(ws: Worksheet, label: Label, value: Any) -> None:
    """Write a value next to its label: in the next free cell, or after the label itself."""

    if value in (None, ""):
        return
    cell = find_label(ws, label.text, label.near)
    if cell is None:
        return
    shown = value.strftime("%d/%m/%Y") if isinstance(value, date) else str(value)
    if not label.inline:
        column = _value_column(ws, cell)
        if column is not None:
            put(ws, cell.row, column, value)
            return
    base = (
        str(cell.value).split(":", 1)[0].rstrip(" _")
        if ":" in str(cell.value)
        else str(cell.value).rstrip(" _")
    )
    cell.value = f"{base}: {shown}"


def locate_rows(
    ws: Worksheet,
    items: Iterable[tuple[str, str | None, str, int]],
    *,
    number_column: str | None,
    label_column: str,
    first: int,
    last: int,
) -> dict[str, int]:
    """The row of each item: by its number (``1.10``) or by the text of its label.

    Args:
        ws (Worksheet): The sheet.
        items (Iterable[tuple[str, str | None, str, int]]): ``(key, number, label, row of the
            template)``.
        number_column (str | None): Column of the item numbers.
        label_column (str): Column of the item texts.
        first (int): First row to look at.
        last (int): Last row to look at.

    Returns:
        dict[str, int]: Row by item key, for the items found.
    """

    numbers: dict[str, int] = {}
    labels: list[tuple[int, Any]] = []
    for row in range(first, min(last, ws.max_row) + 1):
        if number_column:
            raw = value_at(ws, row, number_column)
            if not blank(raw):
                numbers.setdefault(_number_key(raw), row)
        label = value_at(ws, row, label_column)
        if not blank(label):
            labels.append((row, label))
    found: dict[str, int] = {}
    used: set[int] = set()
    for key, item_number, label, expected in items:
        row = numbers.get(_number_key(item_number)) if item_number and number_column else None
        if row is None:
            at = value_at(ws, expected, label_column) if expected <= ws.max_row else None
            if not blank(at) and similar(at, label) >= 0.55 and expected not in used:
                row = expected
        if row is None:
            best = max(
                ((similar(text_, label), r) for r, text_ in labels if r not in used),
                default=(0.0, None),
            )
            if best[0] >= 0.6:
                row = best[1]
        if row is not None:
            found[key] = row
            used.add(row)
    return found


def _number_key(raw: Any) -> str:
    value = str(raw).strip()
    if isinstance(raw, float):
        # 1.1 is read as a float; 1.10 would come back as 1.1, so a text cell is preferred.
        value = repr(raw)
    return value.rstrip(".")


def source_version(ws: Worksheet) -> str | None:
    cell = find_label(ws, "Versión", max_row=8)
    if cell is None:
        return None
    found = re.search(r"\d+", str(cell.value))
    return found.group(0) if found else None


def _copy_rows_to(ws: Workbook, title: str, header: Sequence[str], rows: Sequence[Sequence[Any]]):
    sheet = ws.create_sheet(title[:31])
    sheet.append(list(header))
    for row in rows:
        sheet.append(list(row))


# --- Bindings ---


Reader = Callable[[Worksheet, Definition], list[ParsedInspection]]
Writer = Callable[[Worksheet, Definition, Inspection], None]


@dataclass(frozen=True)
class Binding:
    code: str
    # Text that tells a sheet of this format among the others of a workbook.
    signature: str
    read: Reader
    write: Writer


def item_rows(section: SectionSpec, rows: dict[str, int]) -> list[tuple[str, str | None, str, int]]:
    return [(item.key, item.number, item.label, rows[item.key]) for item in section.items]


def _person(*values: Any) -> str | None:
    return next((text(value) for value in values if text(value)), None)


def checklist_section(definition: Definition, key: str) -> SectionSpec:
    section = definition.section(key)
    if section is None:
        raise InvalidInputError(f"La versión no tiene la sección {key}")
    return section


def percentage(inspection: Inspection) -> str | None:
    return f"{inspection.score:.2f} %" if inspection.score is not None else None


# P.26.F.01 Extintores -----------------------------------------------------------------------

_F01_DATE = Label("FECHA DE LA INSPECCIÓN", "A6")
_F01_RESPONSIBLE = Label("RESPONSABLE", "K6")
_F01_INSPECTOR = Label("Responsable de la revisión", "A47", inline=True)
_F01_CHOICES = (
    ("cilindro_pintura", "G"),
    ("cilindro_golpes", "H"),
    ("manija_transporte", "I"),
    ("manija_disparo", "J"),
    ("presion", "K"),
    ("manometro", "L"),
    ("boquilla", "M"),
    ("manguera", "N"),
    ("aro_seguridad", "O"),
    ("corneta", "P"),
    ("senalizacion", "Q"),
)
_F01_TYPES = (("C", "CO2"), ("D", "ABC – Polvo químico seco"), ("E", "Otro"))


def _f01_last_row(ws: Worksheet) -> int:
    footer = find_label(ws, "Responsable de la revisión", "A47", min_row=10)
    return (footer.row - 1) if footer else 46


def _read_f01(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = []
    for row in range(14, _f01_last_row(ws) + 1):
        values = {key: value_at(ws, row, column) for key, column in _F01_CHOICES}
        location = text(value_at(ws, row, "B"))
        if not location and all(blank(v) for v in values.values()):
            continue
        entry: dict[str, Any] = {"ubicacion": location}
        for column, label in _F01_TYPES:
            raw = value_at(ws, row, column)
            if marked(raw):
                entry["tipo"] = label
                if column == "E" and _alnum(raw) not in _MARKS:
                    entry["tipo_otro"] = text(raw)
                break
        entry["capacidad"] = text(value_at(ws, row, "F"))
        for key, raw in values.items():
            entry[key] = choice(definition, "bm", raw)
        expires = value_at(ws, row, "R")
        entry["fecha_vencimiento"] = parse_date(expires)
        entry["observaciones"] = text(value_at(ws, row, "S")) or (
            None if parse_date(expires) or blank(expires) else f"Vencimiento: {text(expires)}"
        )
        rows.append({k: v for k, v in entry.items() if v is not None})
    if not rows:
        return []
    responsible = text(read_label(ws, _F01_RESPONSIBLE))
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=parse_date(read_label(ws, _F01_DATE, ("RESPONSABLE",))),
            inspector_name=_person(read_label(ws, _F01_INSPECTOR), responsible),
            header={"responsable": responsible},
            sections={"extintores": rows},
        )
    ]


def _write_f01(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    write_label(ws, _F01_DATE, inspection.inspected_on)
    write_label(ws, _F01_RESPONSIBLE, inspection.header.get("responsable"))
    write_label(ws, _F01_INSPECTOR, inspection.inspector_name)
    rows = inspection.sections.get("extintores", [])
    last = _f01_last_row(ws)
    capacity = last - 14 + 1
    for index, entry in enumerate(rows[:capacity]):
        row = 14 + index
        put(ws, row, "B", entry.get("ubicacion"))
        for column, label in _F01_TYPES:
            if entry.get("tipo") == label:
                put(
                    ws,
                    row,
                    column,
                    entry.get("tipo_otro") if column == "E" and entry.get("tipo_otro") else "X",
                )
        put(ws, row, "F", entry.get("capacidad"))
        for key, column in _F01_CHOICES:
            put(ws, row, column, entry.get(key))
        if entry.get("fecha_vencimiento"):
            put(ws, row, "R", date.fromisoformat(entry["fecha_vencimiento"]))
        put(ws, row, "S", entry.get("observaciones"))
    overflow(ws, definition, "extintores", rows[capacity:])


def overflow(ws: Worksheet, definition: Definition, section_key: str, rows: list[dict]) -> None:
    """Rows that do not fit the sheet go to a «Continuación» sheet, one column per field."""

    if not rows:
        return
    section = definition.section(section_key)
    assert section is not None
    _copy_rows_to(
        ws.parent,
        "Continuación",
        [spec.label for spec in section.columns],
        [[row.get(spec.key) for spec in section.columns] for row in rows],
    )


# P.26.F.02 Botiquín y camilla ----------------------------------------------------------------

_F02_DATE = Label("Fecha de Inspección", "A6")
_F02_PLACE = Label("Lugar de la Inspección", "I6")
_F02_LOCATION = Label("Localización del Botiquin", "A9")
_F02_RESPONSIBLE = Label("Nombre de Responsable", "A10")
_F02_NOTES = Label("OBSERVACIONES", "A34", inline=True)
_F02_INSPECTOR = Label("Inspeccionado por", "A35")
_F02_POSITION = Label("Cargo", "A36")
_F02_STRETCHER_NOTES = Label("Observaciones", "J28", inline=True)
_F02_STOPS = ("Lugar de la Inspección", "Reemplazar", "Regular")


def _f02_rows(ws: Worksheet, definition: Definition) -> dict[str, dict[str, int]]:
    elements = checklist_section(definition, "elementos")
    stretcher = checklist_section(definition, "camilla")
    expected_elements = {item.key: 15 + i for i, item in enumerate(elements.items)}
    expected_stretcher = {item.key: 29 + i for i, item in enumerate(stretcher.items)}
    return {
        "elementos": locate_rows(
            ws,
            item_rows(elements, expected_elements),
            number_column="A",
            label_column="B",
            first=13,
            last=28,
        ),
        "camilla": locate_rows(
            ws,
            item_rows(stretcher, expected_stretcher),
            number_column=None,
            label_column="B",
            first=28,
            last=32,
        ),
    }


def _read_f02(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = _f02_rows(ws, definition)
    elements: dict[str, Any] = {}
    for key, row in rows["elementos"].items():
        yes, no = value_at(ws, row, "H"), value_at(ws, row, "I")
        answer = choice(definition, "si_no", yes) if _alnum(yes) in ("si", "no") else None
        if answer is None:
            answer = "SI" if marked(yes) else "NO" if marked(no) else None
        entry = {
            "value": answer,
            "vigencia": parse_date(value_at(ws, row, "J")),
            "observacion": text(value_at(ws, row, "L")),
        }
        if not parse_date(value_at(ws, row, "J")) and text(value_at(ws, row, "J")):
            entry["observacion"] = " ".join(
                filter(None, [f"Vigencia: {text(value_at(ws, row, 'J'))}", entry["observacion"]])
            )
        elements[key] = {k: v for k, v in entry.items() if v is not None}
    stretcher: dict[str, Any] = {}
    for key, row in rows["camilla"].items():
        state, other = value_at(ws, row, "G"), value_at(ws, row, "H")
        answer = choice(definition, "si_no", state) or (
            "SI" if marked(state) else "NO" if marked(other) else None
        )
        if answer:
            stretcher[key] = {"value": answer}
    phones_row = (find_label(ws, "1. Lista de telefonos", "A33") or ws["A33"]).row
    phones_yes, phones_no = value_at(ws, phones_row, "J"), value_at(ws, phones_row, "K")
    phones: dict[str, Any] = {}
    phone_answer = "SI" if marked(phones_yes) else "NO" if marked(phones_no) else None
    if phone_answer:
        phones["value"] = phone_answer
    if marked(value_at(ws, phones_row, "L")):
        phones["actualizado"] = "Sí"
    if not any(v.get("value") for v in elements.values()) and not stretcher:
        return []
    notes = [text(read_label(ws, _F02_NOTES))]
    stretcher_notes = text(read_label(ws, _F02_STRETCHER_NOTES))
    if stretcher_notes:
        notes.append(f"Camilla: {stretcher_notes}")
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=parse_date(read_label(ws, _F02_DATE, _F02_STOPS)),
            inspector_name=text(read_label(ws, _F02_INSPECTOR)),
            header={
                "lugar": text(read_label(ws, _F02_PLACE)),
                "localizacion": text(read_label(ws, _F02_LOCATION, _F02_STOPS)),
                "responsable": text(read_label(ws, _F02_RESPONSIBLE, _F02_STOPS)),
                "cargo_inspector": text(read_label(ws, _F02_POSITION)),
            },
            sections={
                "elementos": elements,
                "camilla": stretcher,
                "verificacion": {"telefonos_emergencia": phones} if phones else {},
            },
            observations=" | ".join(filter(None, notes)) or None,
        )
    ]


def _write_f02(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header = inspection.header
    write_label(ws, _F02_DATE, inspection.inspected_on)
    write_label(ws, _F02_PLACE, header.get("lugar"))
    write_label(ws, _F02_LOCATION, header.get("localizacion"))
    write_label(ws, _F02_RESPONSIBLE, header.get("responsable"))
    write_label(ws, _F02_INSPECTOR, inspection.inspector_name)
    write_label(ws, _F02_POSITION, header.get("cargo_inspector"))
    write_label(ws, _F02_NOTES, inspection.observations)
    rows = _f02_rows(ws, definition)
    for key, row in rows["elementos"].items():
        entry = inspection.sections.get("elementos", {}).get(key, {})
        put(
            ws, row, "H" if entry.get("value") == "SI" else "I", "X" if entry.get("value") else None
        )
        if entry.get("vigencia"):
            put(ws, row, "J", date.fromisoformat(entry["vigencia"]))
        put(ws, row, "L", entry.get("observacion"))
    for key, row in rows["camilla"].items():
        entry = inspection.sections.get("camilla", {}).get(key, {})
        put(ws, row, "G", entry.get("value"))
    phones = inspection.sections.get("verificacion", {}).get("telefonos_emergencia", {})
    phones_row = (find_label(ws, "1. Lista de telefonos", "A33") or ws["A33"]).row
    if phones.get("value"):
        put(ws, phones_row, "J" if phones["value"] == "SI" else "K", "X")
    if phones.get("actualizado") == "Sí":
        put(ws, phones_row, "L", "X")


# P.26.F.03 EPP --------------------------------------------------------------------------------

_F03_AREA = Label("AREA", "A5")
_F03_DATE = Label("FECHA", "K5")
_F03_RESPONSIBLE = Label("NOMBRE DEL RESPONSABLE INSPECCIÓN", "A6")
_F03_NOTES = Label("OBSERVACIONES", "A21")
_F03_COLUMNS = (
    "gafas_cortes",
    "gafas_lentes",
    "gafas_montura",
    "gafas_cordon",
    "capucha_estado",
    "capucha_proteccion",
    "guantes_adecuados",
    "guantes_estado",
    "calzado_componentes",
    "calzado_suela",
    "calzado_puntera",
    "traje_estado",
    "traje_pasamontana",
    "traje_gorro",
)


def _f03_rows(ws: Worksheet) -> range:
    footer = find_label(ws, "OBSERVACIONES", "A21", min_row=12)
    return range(12, (footer.row if footer else 21))


def _read_f03(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    people = []
    for row in _f03_rows(ws):
        name = text(value_at(ws, row, "A"))
        answers = {
            key: choice(definition, "si_no_na", value_at(ws, row, 4 + index))
            for index, key in enumerate(_F03_COLUMNS)
        }
        if not name and not any(answers.values()):
            continue
        entry = {"nombre": name, "identificacion": text(value_at(ws, row, "C")), **answers}
        people.append({k: v for k, v in entry.items() if v is not None})
    if not people:
        return []
    responsible = text(read_label(ws, _F03_RESPONSIBLE, ("FIRMA",), min_row=5))
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=parse_date(read_label(ws, _F03_DATE, min_row=5)),
            inspector_name=responsible,
            header={
                "area": text(read_label(ws, _F03_AREA, ("FECHA",), min_row=5)),
                "responsable": responsible,
            },
            sections={"personal": people},
            observations=text(read_label(ws, _F03_NOTES, min_row=12)),
        )
    ]


def _write_f03(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    write_label(ws, _F03_AREA, inspection.header.get("area"))
    write_label(ws, _F03_DATE, inspection.inspected_on)
    write_label(ws, _F03_RESPONSIBLE, inspection.header.get("responsable"))
    write_label(ws, _F03_NOTES, inspection.observations)
    rows = list(_f03_rows(ws))
    people = inspection.sections.get("personal", [])
    for row, entry in zip(rows, people, strict=False):
        put(ws, row, "A", entry.get("nombre"))
        put(ws, row, "C", entry.get("identificacion"))
        for index, key in enumerate(_F03_COLUMNS):
            put(ws, row, 4 + index, entry.get(key))
    overflow(ws, definition, "personal", people[len(rows) :])


# P.26.F.04 Instalaciones y equipos (one inspection per week of the sheet) ---------------------

_F04_MONTH = Label("DEL MES DE", "B6")
_F04_SITE = Label("SEDE", "I6")
_F04_VERIFIED = Label("VERIFICADO POR/ CARGO", "B8")
_F04_GRADED = Label("CALIFICADO POR/ CARGO", "B10")
_F04_SCORE = Label("PORCENTAJE OBTENIDO", "G10")
_F04_WEEKS = ("C", "D", "E", "F", "G")
_F04_FIELDS = {
    "instalaciones": {"observacion": "H", "accion_mejora": "L"},
    "equipos": {"fm": "H", "dm": "I", "observacion": "J", "accion_mejora": "L"},
}


def _f04_rows(ws: Worksheet, definition: Definition) -> dict[str, dict[str, int]]:
    places = checklist_section(definition, "instalaciones")
    equipment = checklist_section(definition, "equipos")
    return {
        "instalaciones": locate_rows(
            ws,
            item_rows(places, {item.key: 15 + i for i, item in enumerate(places.items)}),
            number_column="A",
            label_column="B",
            first=14,
            last=33,
        ),
        "equipos": locate_rows(
            ws,
            item_rows(equipment, {item.key: 37 + i for i, item in enumerate(equipment.items)}),
            number_column="A",
            label_column="B",
            first=36,
            last=49,
        ),
    }


def _week_date(month: str | None, week: int) -> date | None:
    start = month_start(month)
    if start is None:
        return None
    last = monthrange(start.year, start.month)[1]
    return start.replace(day=min(1 + 7 * (week - 1), last))


def spread(
    ws: Worksheet,
    definition: Definition,
    rows: dict[str, dict[str, int]],
    columns: Sequence[str],
    scale: str,
    fields: dict[str, dict[str, str]],
    convert: Callable[[Any], Any],
) -> dict[int, dict[str, dict[str, Any]]]:
    """Answers of a sheet with one column per inspection: by column index, then section.

    The item's notes (observation, action, maintenance) go with the columns where the item went
    wrong, or with the last one that rated it.
    """

    by_column: dict[int, dict[str, dict[str, Any]]] = {}
    for section_key, section_rows in rows.items():
        section = checklist_section(definition, section_key)
        kinds = {item.key: item.type for item in section.items}
        for key, row in section_rows.items():
            rated: list[int] = []
            wrong: list[int] = []
            for index, column in enumerate(columns):
                raw = value_at(ws, row, column)
                if kinds[key] == "number":
                    value = number(raw)
                else:
                    value = convert(raw)
                if value is None:
                    continue
                by_column.setdefault(index, {}).setdefault(section_key, {})[key] = {"value": value}
                rated.append(index)
                if kinds[key] != "number" and value in {
                    o.value for o in definition.scales[scale] if o.tone == "bad"
                }:
                    wrong.append(index)
            notes = {}
            for field_key, column in fields.get(section_key, {}).items():
                raw = value_at(ws, row, column)
                notes[field_key] = parse_date(raw) if field_key == "fm" else text(raw)
                if field_key == "fm" and notes[field_key] is None and text(raw):
                    notes["observacion"] = " ".join(
                        filter(None, [f"FM: {text(raw)}", notes.get("observacion")])
                    )
            notes = {k: v for k, v in notes.items() if v is not None}
            for index in wrong or rated[-1:]:
                by_column[index][section_key][key].update(notes)
    return by_column


def _read_f04(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = _f04_rows(ws, definition)
    month = parse_month(read_label(ws, _F04_MONTH, ("SEDE",)))
    site = text(read_label(ws, _F04_SITE))
    verified = text(read_label(ws, _F04_VERIFIED))
    graded = text(read_label(ws, _F04_GRADED, ("PORCENTAJE",)))
    by_week = spread(
        ws,
        definition,
        rows,
        _F04_WEEKS,
        "bien_mal",
        _F04_FIELDS,
        lambda raw: choice(definition, "bien_mal", raw),
    )
    return [
        ParsedInspection(
            sheet=ws.title,
            label=f"{ws.title} · semana {index + 1}",
            inspected_on=_week_date(month, index + 1),
            inspector_name=_person(verified, graded),
            header={
                "mes": month,
                "semana": str(index + 1),
                "sede": site,
                "verificado_por": verified,
                "calificado_por": graded,
            },
            sections={
                "instalaciones": answers.get("instalaciones", {}),
                "equipos": answers.get("equipos", {}),
            },
        )
        for index, answers in sorted(by_week.items())
    ]


def _write_f04(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header = inspection.header
    month = header.get("mes")
    if month:
        year, number_ = month.split("-")
        write_label(ws, _F04_MONTH, f"{_MONTH_NAMES[int(number_)]} {year}")
    write_label(ws, _F04_SITE, header.get("sede"))
    write_label(ws, _F04_VERIFIED, header.get("verificado_por"))
    write_label(ws, _F04_GRADED, header.get("calificado_por"))
    write_label(ws, _F04_SCORE, percentage(inspection))
    week = int(header.get("semana") or 1)
    column = _F04_WEEKS[min(max(week, 1), 5) - 1]
    for section_key, section_rows in _f04_rows(ws, definition).items():
        answers = inspection.sections.get(section_key, {})
        for key, row in section_rows.items():
            entry = answers.get(key, {})
            if "value" in entry:
                put(ws, row, column, int(entry["value"]))
            for field_key, field_column in _F04_FIELDS[section_key].items():
                value = entry.get(field_key)
                if value:
                    put(
                        ws,
                        row,
                        field_column,
                        date.fromisoformat(value) if field_key == "fm" else value,
                    )


# P.26.F.05 Preoperacional montacargas (one inspection per day and shift) ----------------------

_F05_FOLLOW_UP = Label("Fecha de Seguimiento", "B6")
_F05_RESPONSIBLE = Label("Responsable", "N6")
_F05_INSPECTOR = Label("Inspeccionado por", "B7")
_F05_BRAND = Label("Marca", "J7")
_F05_MODEL = Label("Modelo", "R7")
_F05_SERIAL = Label("Serial", "V7")
_F05_SUPERVISOR = Label("Supervisor", "B8")
_F05_WEEK_FROM = Label("Semana de", "J8")
_F05_WEEK_TO = Label("Al", "R8")
_F05_MONTH = Label("Mes de", "V8")
_F05_SITE = Label("Sede", "B9")
_F05_PLACE = Label("Ubicación", "J9")
_F05_NOTES = Label("Recomendaciones / Observaciones", "B45")
_F05_STOPS = ("Marca", "Modelo", "Serial", "Semana de", "Al:", "Mes de", "Ubicación", "Responsable")
# Sunday to Saturday, first and second shift: J..W.
_F05_COLUMNS = tuple(get_column_letter(column) for column in range(10, 24))
_F05_SHIFTS = ("1er turno", "2do turno")
_F05_DAYS = ("DOM", "LUN", "MAR", "MIE", "JUE", "VIE", "SAB")
# Python weekday of each day of the sheet (DOM first).
_F05_WEEKDAYS = (6, 0, 1, 2, 3, 4, 5)


def _f05_rows(ws: Worksheet, definition: Definition) -> dict[str, dict[str, int]]:
    found: dict[str, dict[str, int]] = {}
    expected_start = {"externa": 13, "motor": 24, "cabina": 37}
    for key, start in expected_start.items():
        section = checklist_section(definition, key)
        found[key] = locate_rows(
            ws,
            item_rows(section, {item.key: start + i for i, item in enumerate(section.items)}),
            number_column=None,
            label_column="B",
            first=12,
            last=45,
        )
    return found


def _f05_value(definition: Definition, raw: Any) -> str | None:
    if blank(raw):
        return None
    key = _alnum(raw)
    if key == "1":
        return "C"
    if key == "0":
        return "NC"
    return choice(definition, "c_nc_na", raw) or ("C" if key in _MARKS else None)


def _f05_dates(ws: Worksheet) -> tuple[date | None, date | None]:
    follow_up = parse_date(read_label(ws, _F05_FOLLOW_UP, _F05_STOPS))
    start = parse_date(
        read_label(ws, _F05_WEEK_FROM, _F05_STOPS), follow_up.year if follow_up else None
    )
    return start, follow_up


def _day_in_week(start: date, weekday: int) -> date:
    for offset in range(7):
        day = start + timedelta(days=offset)
        if day.weekday() == weekday:
            return day
    return start


def _read_f05(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = _f05_rows(ws, definition)
    not_applicable: set[tuple[str, str]] = set()
    for section_key, section_rows in rows.items():
        for key, row in section_rows.items():
            if marked(value_at(ws, row, "Y")) and not marked(value_at(ws, row, "X")):
                not_applicable.add((section_key, key))
    by_column = spread(
        ws, definition, rows, _F05_COLUMNS, "c_nc_na", {}, lambda raw: _f05_value(definition, raw)
    )
    for section_key, key in not_applicable:
        for answers in by_column.values():
            entry = answers.get(section_key, {}).get(key)
            if entry is not None and not isinstance(entry.get("value"), float):
                entry["value"] = "NA"
    start, follow_up = _f05_dates(ws)
    header = {
        "sede": text(read_label(ws, _F05_SITE, _F05_STOPS)),
        "ubicacion": text(read_label(ws, _F05_PLACE)),
        "marca": text(read_label(ws, _F05_BRAND, _F05_STOPS)),
        "modelo": text(read_label(ws, _F05_MODEL, _F05_STOPS)),
        "serial": text(read_label(ws, _F05_SERIAL, _F05_STOPS)),
        "supervisor": text(read_label(ws, _F05_SUPERVISOR, _F05_STOPS)),
        "responsable": text(read_label(ws, _F05_RESPONSIBLE, _F05_STOPS)),
    }
    inspector = text(read_label(ws, _F05_INSPECTOR, _F05_STOPS))
    notes_cell = find_label(ws, _F05_NOTES.text, _F05_NOTES.near)
    notes = [text(read_label(ws, _F05_NOTES))]
    if notes_cell is not None:
        notes += [text(value_at(ws, notes_cell.row + offset, "B")) for offset in (1, 2)]
    observations = " ".join(filter(None, notes)) or None
    parsed = []
    for index, answers in sorted(by_column.items()):
        day, shift = divmod(index, 2)
        if start is not None:
            inspected_on = _day_in_week(start, _F05_WEEKDAYS[day])
        elif follow_up is not None and len(by_column) == 1:
            inspected_on = follow_up
        else:
            inspected_on = None
        parsed.append(
            ParsedInspection(
                sheet=ws.title,
                label=f"{ws.title} · {_F05_DAYS[day]} {_F05_SHIFTS[shift]}",
                inspected_on=inspected_on,
                inspector_name=inspector,
                header={**header, "turno": _F05_SHIFTS[shift]},
                sections={key: answers.get(key, {}) for key in ("externa", "motor", "cabina")},
                observations=observations,
                day_offset=day,
            )
        )
    return parsed


def _write_f05(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header = inspection.header
    day = inspection.inspected_on
    sunday = day - timedelta(days=(day.weekday() + 1) % 7)
    write_label(ws, _F05_FOLLOW_UP, day)
    write_label(ws, _F05_RESPONSIBLE, header.get("responsable"))
    write_label(ws, _F05_INSPECTOR, inspection.inspector_name)
    write_label(ws, _F05_BRAND, header.get("marca"))
    write_label(ws, _F05_MODEL, header.get("modelo"))
    write_label(ws, _F05_SERIAL, header.get("serial"))
    write_label(ws, _F05_SUPERVISOR, header.get("supervisor"))
    write_label(ws, _F05_WEEK_FROM, sunday)
    write_label(ws, _F05_WEEK_TO, sunday + timedelta(days=6))
    write_label(ws, _F05_MONTH, _MONTH_NAMES[day.month])
    write_label(ws, _F05_SITE, header.get("sede"))
    write_label(ws, _F05_PLACE, header.get("ubicacion"))
    notes_cell = find_label(ws, _F05_NOTES.text, _F05_NOTES.near)
    if notes_cell is not None and inspection.observations:
        put(ws, notes_cell.row + 1, "B", inspection.observations)
    shift = 1 if header.get("turno") == _F05_SHIFTS[1] else 0
    column = _F05_COLUMNS[_F05_WEEKDAYS.index(day.weekday()) * 2 + shift]
    shown = {"C": 1, "NC": 0, "NA": "NA"}
    for section_key, section_rows in _f05_rows(ws, definition).items():
        answers = inspection.sections.get(section_key, {})
        for key, row in section_rows.items():
            value = answers.get(key, {}).get("value")
            if value is None:
                continue
            put(ws, row, column, value if isinstance(value, float) else shown.get(value, value))
            if not isinstance(value, float):
                put(ws, row, "X" if value != "NA" else "Y", "X")


# P.26.F.06 Seguridad general ------------------------------------------------------------------

_F06_AREA = Label("Área o Sección", "A5")
_F06_DATE = Label("Fecha de la inspección", "A6")
_F06_RESPONSIBLE = Label("Responsable (s) de la Inspección", "A7")
_F06_CLOSING = {
    "observaciones_generales": Label("OBSERVACIONES GENERALES", "A48", inline=True),
    "aspectos_resaltar": Label("ASPECTOS A RESALTAR", "A49", inline=True),
    "recomendaciones_generales": Label("RECOMENDACIONES GENERALES", "A50", inline=True),
}
_F06_SECTIONS = (
    "puesto_trabajo",
    "electricas",
    "locativo",
    "herramientas",
    "orden_aseo",
    "emergencias",
)
_F06_MARKS = (("C", "SI"), ("D", "NO"), ("E", "NA"))


def _f06_rows(ws: Worksheet, definition: Definition) -> dict[str, dict[str, int]]:
    row = 9
    found = {}
    used: set[int] = set()
    for key in _F06_SECTIONS:
        section = checklist_section(definition, key)
        expected = {item.key: row + i for i, item in enumerate(section.items)}
        located = locate_rows(
            ws, item_rows(section, expected), number_column=None, label_column="B", first=9, last=47
        )
        found[key] = {k: r for k, r in located.items() if r not in used}
        used.update(found[key].values())
        row += len(section.items)
    return found


def _read_f06(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    sections: dict[str, Any] = {}
    answered = False
    for section_key, section_rows in _f06_rows(ws, definition).items():
        answers = {}
        for key, row in section_rows.items():
            value = next((v for column, v in _F06_MARKS if marked(value_at(ws, row, column))), None)
            entry = {
                "value": value,
                "observacion": text(value_at(ws, row, "F")),
                "recomendacion": text(value_at(ws, row, "I")),
                "fecha_ejecucion": parse_date(value_at(ws, row, "L")),
            }
            entry = {k: v for k, v in entry.items() if v is not None}
            if entry:
                answers[key] = entry
                answered = answered or value is not None
        sections[section_key] = answers
    if not answered:
        return []
    sections["cierre"] = {key: text(read_label(ws, label)) for key, label in _F06_CLOSING.items()}
    responsible = text(read_label(ws, _F06_RESPONSIBLE, ("Firma",)))
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=parse_date(read_label(ws, _F06_DATE)),
            inspector_name=responsible,
            header={"area": text(read_label(ws, _F06_AREA)), "responsables": responsible},
            sections={
                k: (
                    {kk: vv for kk, vv in v.items() if vv is not None} if isinstance(v, dict) else v
                )
                for k, v in sections.items()
            },
        )
    ]


def _write_f06(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    write_label(ws, _F06_AREA, inspection.header.get("area"))
    write_label(ws, _F06_DATE, inspection.inspected_on)
    write_label(ws, _F06_RESPONSIBLE, inspection.header.get("responsables"))
    for section_key, section_rows in _f06_rows(ws, definition).items():
        answers = inspection.sections.get(section_key, {})
        for key, row in section_rows.items():
            entry = answers.get(key, {})
            for column, value in _F06_MARKS:
                if entry.get("value") == value:
                    put(ws, row, column, "X")
            put(ws, row, "F", entry.get("observacion"))
            put(ws, row, "I", entry.get("recomendacion"))
            if entry.get("fecha_ejecucion"):
                put(ws, row, "L", date.fromisoformat(entry["fecha_ejecucion"]))
    closing = inspection.sections.get("cierre", {})
    for key, label in _F06_CLOSING.items():
        write_label(ws, label, closing.get(key))


# P.26.F.07 Techos y estructura ----------------------------------------------------------------

_F07_DATE = Label("FECHA DE INSPECCION", "B7")
_F07_SITE = Label("SEDE", "G7")
_F07_VERIFIED = Label("VERIFICADO POR/ CARGO", "B9")
_F07_MONTH = Label("DEL MES DE", "G9")
_F07_GRADED = Label("CALIFICADO POR/ CARGO", "B11")
_F07_SCORE = Label("PORCENTAJE OBTENIDO", "G11")
_F07_STOPS = ("SEDE", "DEL MES DE", "PORCENTAJE")


def _f07_rows(ws: Worksheet, definition: Definition) -> dict[str, int]:
    section = checklist_section(definition, "techos")
    return locate_rows(
        ws,
        item_rows(section, {item.key: 17 + i for i, item in enumerate(section.items)}),
        number_column="A",
        label_column="B",
        first=16,
        last=30,
    )


def _read_f07(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    answers: dict[str, Any] = {}
    for key, row in _f07_rows(ws, definition).items():
        meets, fails, na = (value_at(ws, row, column) for column in ("C", "D", "E"))
        if _alnum(meets) == "0":
            value = "NC"
        elif marked(meets):
            value = "C"
        elif marked(fails):
            value = "NC"
        elif marked(na):
            value = "NA"
        else:
            value = None
        fm = value_at(ws, row, "F")
        entry = {
            "value": value,
            "fm": parse_date(fm),
            "dm": text(value_at(ws, row, "G")),
            "observacion": text(value_at(ws, row, "H")),
            "accion_mejora": text(value_at(ws, row, "J")),
        }
        if parse_date(fm) is None and text(fm):
            entry["observacion"] = " ".join(filter(None, [f"FM: {text(fm)}", entry["observacion"]]))
        entry = {k: v for k, v in entry.items() if v is not None}
        if entry:
            answers[key] = entry
    if not any("value" in entry for entry in answers.values()):
        return []
    inspected_on = parse_date(read_label(ws, _F07_DATE, _F07_STOPS))
    verified = text(read_label(ws, _F07_VERIFIED, _F07_STOPS))
    graded = text(read_label(ws, _F07_GRADED, _F07_STOPS))
    month = parse_month(
        read_label(ws, _F07_MONTH, _F07_STOPS), inspected_on.year if inspected_on else None
    )
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=inspected_on or month_start(month),
            inspector_name=_person(verified, graded),
            header={
                "mes": month,
                "sede": text(read_label(ws, _F07_SITE, _F07_STOPS)),
                "verificado_por": verified,
                "calificado_por": graded,
            },
            sections={"techos": answers},
        )
    ]


def _write_f07(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header = inspection.header
    write_label(ws, _F07_DATE, inspection.inspected_on)
    write_label(ws, _F07_SITE, header.get("sede"))
    write_label(ws, _F07_VERIFIED, header.get("verificado_por"))
    if header.get("mes"):
        year, month = header["mes"].split("-")
        write_label(ws, _F07_MONTH, f"{_MONTH_NAMES[int(month)]} {year}")
    write_label(ws, _F07_GRADED, header.get("calificado_por"))
    write_label(ws, _F07_SCORE, percentage(inspection))
    answers = inspection.sections.get("techos", {})
    columns = {"C": "C", "NC": "D", "NA": "E"}
    for key, row in _f07_rows(ws, definition).items():
        entry = answers.get(key, {})
        if entry.get("value") in columns:
            put(ws, row, columns[entry["value"]], "X")
        if entry.get("fm"):
            put(ws, row, "F", date.fromisoformat(entry["fm"]))
        put(ws, row, "G", entry.get("dm"))
        put(ws, row, "H", entry.get("observacion"))
        put(ws, row, "J", entry.get("accion_mejora"))


BINDINGS: dict[str, Binding] = {
    binding.code: binding
    for binding in (
        Binding("P.26.F.01", "INSPECCIÓN EXTINTORES", _read_f01, _write_f01),
        Binding("P.26.F.02", "INSPECCIÓN BOTIQUÍN", _read_f02, _write_f02),
        Binding("P.26.F.03", "INSPECCIÓN ELEMENTOS DE PROTECCIÓN", _read_f03, _write_f03),
        Binding("P.26.F.04", "INSPECCIÓN ESTADO INSTALACIONES", _read_f04, _write_f04),
        Binding("P.26.F.05", "INSPECCIÓN PREOPERACIONAL", _read_f05, _write_f05),
        Binding("P.26.F.06", "INSPECCIÓN SEGURIDAD GENERAL", _read_f06, _write_f06),
        Binding("P.26.F.07", "INSPECCIÓN TECHOS", _read_f07, _write_f07),
    )
}


def _is_format_sheet(ws: Worksheet, binding: Binding) -> bool:
    code, title = norm(binding.code), norm(binding.signature)
    for row in ws.iter_rows(max_row=10):
        for cell in row:
            if isinstance(cell.value, str):
                folded = norm(cell.value)
                if code in folded or folded.startswith(title):
                    return True
    return False


def _clean_parsed(item: ParsedInspection) -> ParsedInspection:
    """Drop empty values and turn dates into ISO text, as the API receives them."""

    def tidy(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: tidy(v) for k, v in value.items() if v is not None and v != {}}
        if isinstance(value, list):
            return [tidy(v) for v in value]
        if isinstance(value, date):
            return value.isoformat()
        return value

    return ParsedInspection(
        sheet=item.sheet,
        label=item.label,
        inspected_on=item.inspected_on,
        inspector_name=item.inspector_name,
        header=tidy(item.header),
        sections=tidy(item.sections),
        observations=item.observations,
        day_offset=item.day_offset,
    )


def open_workbook(content: bytes, data_only: bool = False) -> Workbook:
    # The SIG sheets carry Excel's extended data validations (the SI/NO lists), which openpyxl
    # does not keep and warns about on every load.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Data Validation extension", category=UserWarning)
        return load_workbook(BytesIO(content), data_only=data_only)


class OpenpyxlWorkbookCodec:
    """The original sheets of the formats, read and written with openpyxl."""

    def __init__(
        self, bindings: Mapping[str, Binding] | None = None, templates: Path = TEMPLATES
    ) -> None:
        """Create the codec.

        Args:
            bindings (Mapping[str, Binding] | None): Binding by format code; SST's by default
                (``bindings.ALL_BINDINGS`` has every area's).
            templates (Path): Folder of the original workbooks shipped with the API.
        """

        self.bindings = BINDINGS if bindings is None else bindings
        self.templates = templates

    def supports(self, code: str) -> bool:
        return code in self.bindings

    def read(self, code: str, definition: Definition, content: bytes) -> ParsedWorkbook:
        binding = self.bindings[code]
        try:
            workbook = open_workbook(content, data_only=True)
        except Exception as exc:  # noqa: BLE001 - any unreadable file is the user's input
            raise InvalidInputError("No se pudo leer el Excel: ¿es un .xlsx válido?") from exc
        sheets = [ws for ws in workbook.worksheets if ws.sheet_state == "visible"]
        matching = [ws for ws in sheets if _is_format_sheet(ws, binding)]
        issues: list[str] = []
        if not matching:
            raise InvalidInputError(f"El archivo no tiene hojas del formato {code}")
        skipped = [ws.title for ws in sheets if ws not in matching]
        if skipped:
            issues.append(f"Hojas que no son del formato: {', '.join(skipped)}")
        inspections: list[ParsedInspection] = []
        versions: set[str] = set()
        for ws in matching:
            version = source_version(ws)
            if version:
                versions.add(version)
            found = binding.read(ws, definition)
            if not found:
                issues.append(f"La hoja «{ws.title}» no tiene respuestas")
            inspections.extend(_clean_parsed(item) for item in found)
        return ParsedWorkbook(
            inspections=tuple(inspections),
            issues=tuple(issues),
            source_version=", ".join(sorted(versions)) or None,
        )

    def write(
        self, code: str, definition: Definition, inspection: Inspection, template: bytes
    ) -> bytes:
        binding = self.bindings[code]
        workbook = open_workbook(template)
        sheet = next(
            (ws for ws in workbook.worksheets if _is_format_sheet(ws, binding)), workbook.active
        )
        binding.write(sheet, definition, inspection)
        workbook.active = workbook.worksheets.index(sheet)
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()

    def bundled_template(self, code: str, version: str) -> bytes | None:
        path = self.templates / f"{code}_v{version}.xlsx"
        return path.read_bytes() if path.is_file() else None


__all__ = ["BINDINGS", "OpenpyxlWorkbookCodec", "parse_date", "parse_month"]
