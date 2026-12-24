"""The bindings of Ambiental's formats to their original Excel sheets.

Same rules as ``workbook``: labels are looked for at their cell and then anywhere, and what is
written on a template reads back the same. The sheets that keep a list of dated rows (aforos,
baños, cloro) give one inspection per date; the weekly and monthly ones, one per day with answers.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from app.modules.sig_formats.domain.definition import Definition
from app.modules.sig_formats.domain.entities import Inspection
from app.modules.sig_formats.domain.ports import ParsedInspection
from app.modules.sig_formats.infrastructure import workbook as wb
from app.modules.sig_formats.infrastructure.workbook import Binding, Label

ENVIRONMENTAL_BINDINGS: dict[str, Binding] = {}


# P.26.F.09 Inspección ambiental ---------------------------------------------------------------

_F09_DATE = Label("FECHA DE INSPECCION", "B6")
_F09_SITE = Label("SEDE", "H6")
_F09_VERIFIED = Label("VERIFICADO POR", "B8")
_F09_MONTH = Label("DEL MES DE", "H8")
_F09_GRADED = Label("CALIFICADO POR", "B10")
_F09_SCORE = Label("PORCENTAJE OBTENIDO", "H10")
_F09_STOPS = ("SEDE", "DEL MES DE", "PORCENTAJE")
# First and last row of each section, its blank lines included.
_F09_SECTIONS = {
    "residuos": (14, 26),
    "agua": (29, 34),
    "energia": (37, 44),
    "papel": (47, 53),
    "otros": (56, 62),
}
_F09_MARKS = {"NC": "C", "C": "D", "NA": "E"}


def _checklist_rows(
    ws: Worksheet, definition: Definition, places: dict[str, tuple[int, int]]
) -> dict[str, dict[str, int]]:
    """The row of each numbered item, section by section."""

    found = {}
    for key, (first, last) in places.items():
        section = wb.checklist_section(definition, key)
        expected = {item.key: first + i for i, item in enumerate(section.items)}
        found[key] = wb.locate_rows(
            ws,
            wb.item_rows(section, expected),
            number_column="A",
            label_column="B",
            first=first,
            last=last,
        )
    return found


def _read_f09(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    sections: dict[str, Any] = {}
    for key, rows in _checklist_rows(ws, definition, _F09_SECTIONS).items():
        answers = {}
        for item, row in rows.items():
            fails, meets, na = (wb.value_at(ws, row, column) for column in ("C", "D", "E"))
            # The sheet asks for 1 under C and 0 under NC; an X under either reads the same.
            if wb.marked(meets):
                value = "C"
            elif not wb.blank(meets) or not wb.blank(fails):
                value = "NC"
            else:
                value = None if wb.blank(na) else "NA"
            entry = {
                "value": value,
                "observacion": wb.text(wb.value_at(ws, row, "F")),
                "accion_mejora": wb.text(wb.value_at(ws, row, "H")),
            }
            entry = {k: v for k, v in entry.items() if v is not None}
            if entry:
                answers[item] = entry
        sections[key] = answers
    if not any("value" in entry for answers in sections.values() for entry in answers.values()):
        return []
    inspected_on = wb.parse_date(wb.read_label(ws, _F09_DATE, _F09_STOPS))
    verified = wb.text(wb.read_label(ws, _F09_VERIFIED, _F09_STOPS))
    graded = wb.text(wb.read_label(ws, _F09_GRADED, _F09_STOPS))
    month = wb.parse_month(
        wb.read_label(ws, _F09_MONTH, _F09_STOPS), inspected_on.year if inspected_on else None
    )
    return [
        ParsedInspection(
            sheet=ws.title,
            label=ws.title,
            inspected_on=inspected_on or wb.month_start(month),
            inspector_name=verified or graded,
            header={
                "sede": wb.text(wb.read_label(ws, _F09_SITE, _F09_STOPS)),
                "mes": month,
                "verificado_por": verified,
                "calificado_por": graded,
            },
            sections=sections,
        )
    ]


def _write_f09(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header = inspection.header
    wb.write_label(ws, _F09_DATE, inspection.inspected_on)
    wb.write_label(ws, _F09_SITE, header.get("sede"))
    wb.write_label(ws, _F09_VERIFIED, header.get("verificado_por"))
    wb.write_label(ws, _F09_MONTH, wb.month_name(header.get("mes")))
    wb.write_label(ws, _F09_GRADED, header.get("calificado_por"))
    wb.write_label(ws, _F09_SCORE, wb.percentage(inspection))
    for key, rows in _checklist_rows(ws, definition, _F09_SECTIONS).items():
        answers = inspection.sections.get(key, {})
        for item, row in rows.items():
            entry = answers.get(item, {})
            if entry.get("value") in _F09_MARKS:
                shown = {"C": 1, "NC": 0, "NA": "X"}[entry["value"]]
                wb.put(ws, row, _F09_MARKS[entry["value"]], shown)
            wb.put(ws, row, "F", entry.get("observacion"))
            wb.put(ws, row, "H", entry.get("accion_mejora"))


ENVIRONMENTAL_BINDINGS["P.26.F.09"] = Binding(
    "P.26.F.09", "INSPECCION AMBIENTAL", _read_f09, _write_f09
)

# Sheets with a list of dated rows ---------------------------------------------------------------


@dataclass(frozen=True)
class _Dated:
    """The labels of a sheet whose rows carry their own date."""

    site: Label
    verified: Label
    date: Label
    stops: tuple[str, ...] = ("FECHA", "VERIFICADO")


def _by_date(
    ws: Worksheet,
    labels: _Dated,
    section: str,
    rows: Iterable[tuple[date | None, dict[str, Any]]],
    observations: str | None = None,
) -> list[ParsedInspection]:
    """One inspection per date; a row without its date takes the one above, or the sheet's."""

    current = wb.parse_date(wb.read_label(ws, labels.date, labels.stops, min_row=5))
    grouped: dict[date | None, list[dict[str, Any]]] = {}
    for day, entry in rows:
        current = day or current
        grouped.setdefault(current, []).append({k: v for k, v in entry.items() if v is not None})
    verified = wb.text(wb.read_label(ws, labels.verified, labels.stops, min_row=5))
    return [
        ParsedInspection(
            sheet=ws.title,
            label=f"{ws.title} · {day:%d/%m/%Y}" if day else ws.title,
            inspected_on=day,
            inspector_name=verified,
            header={
                "sede": wb.text(wb.read_label(ws, labels.site, labels.stops, min_row=5)),
                "verificado_por": verified,
            },
            sections={section: entries},
            observations=observations,
        )
        for day, entries in grouped.items()
    ]


def _write_dated(ws: Worksheet, labels: _Dated, inspection: Inspection) -> None:
    wb.write_label(ws, labels.site, inspection.header.get("sede"))
    wb.write_label(ws, labels.verified, inspection.header.get("verificado_por"))
    wb.write_label(ws, labels.date, inspection.inspected_on)


def _clock(value: Any) -> str | None:
    """``HH:MM`` out of a cell: a time, a date with time, ``14:30`` or ``2:30 pm``."""

    if isinstance(value, (datetime, time)):
        return f"{value:%H:%M}"
    if wb.blank(value):
        return None
    found = re.search(r"(\d{1,2})\s*[:.]\s*(\d{2})", str(value))
    if found is None:
        return None
    hour, minute = int(found.group(1)), int(found.group(2))
    folded = re.sub(r"[^a-z]", "", wb.norm(value))
    if folded.endswith("pm") and hour < 12:
        hour += 12
    elif folded.endswith("am") and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


# P.31.F.01 Monitoreo cloro residual -------------------------------------------------------------

_CHLORINE = _Dated(
    site=Label("Sede", "B7"), verified=Label("Verificado por", "F7"), date=Label("Fecha", "F6")
)
_CHLORINE_MONTH = Label("Mes", "B6")
_CHLORINE_ROWS = range(10, 41)


def _read_chlorine(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = []
    for row in _CHLORINE_ROWS:
        meets, fails = wb.value_at(ws, row, "I"), wb.value_at(ws, row, "J")
        entry = {
            "sitio": wb.text(wb.value_at(ws, row, "B")),
            "hora": _clock(wb.value_at(ws, row, "F")),
            "cloro": wb.number(wb.value_at(ws, row, "G")),
            "ph": wb.number(wb.value_at(ws, row, "H")),
            "cumple": "C" if wb.marked(meets) else "NC" if wb.marked(fails) else None,
            "observacion": wb.text(wb.value_at(ws, row, "K")),
            "responsable": wb.text(wb.value_at(ws, row, "L")),
        }
        if any(value is not None for value in entry.values()):
            rows.append((wb.parse_date(wb.value_at(ws, row, "E")), entry))
    return _by_date(
        ws,
        _CHLORINE,
        "tomas",
        rows,
        wb.text(wb.read_label(ws, Label("Observaciones/ Acción Correctiva", "A42", inline=True))),
    )


def _write_chlorine(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    _write_dated(ws, _CHLORINE, inspection)
    wb.write_label(ws, _CHLORINE_MONTH, wb.month_name(f"{inspection.inspected_on:%Y-%m}"))
    wb.write_label(
        ws,
        Label("Observaciones/ Acción Correctiva", "A42", inline=True),
        inspection.observations,
    )
    entries = inspection.sections.get("tomas", [])
    for row, entry in zip(_CHLORINE_ROWS, entries, strict=False):
        wb.put(ws, row, "B", entry.get("sitio"))
        wb.put(ws, row, "E", inspection.inspected_on)
        wb.put(ws, row, "F", entry.get("hora"))
        wb.put(ws, row, "G", entry.get("cloro"))
        wb.put(ws, row, "H", entry.get("ph"))
        if entry.get("cumple"):
            wb.put(ws, row, "I" if entry["cumple"] == "C" else "J", "X")
        wb.put(ws, row, "K", entry.get("observacion"))
        wb.put(ws, row, "L", entry.get("responsable"))
    wb.overflow(ws, definition, "tomas", entries[len(_CHLORINE_ROWS) :])


ENVIRONMENTAL_BINDINGS["P.31.F.01"] = Binding(
    "P.31.F.01", "MONITOREO CLORO RESIDUAL", _read_chlorine, _write_chlorine
)


__all__ = ["ENVIRONMENTAL_BINDINGS"]
