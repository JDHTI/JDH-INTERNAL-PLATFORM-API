"""The bindings of Ambiental's formats to their original Excel sheets.

Same rules as ``workbook``: labels are looked for at their cell and then anywhere, and what is
written on a template reads back the same. The sheets that keep a list of dated rows (aforos,
baños, cloro) give one inspection per date; the weekly and monthly ones, one per day with answers.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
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

# P.32.F.01 Verificación limpieza y desinfección (one inspection per day of the week) ------------

_DAYS = ("LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM")
_DAY_COLUMNS = ("C", "D", "E", "F", "G", "H", "I")
_CLEANING_WEEK = Label("SEMANA DEL MES DE", "B6")
_CLEANING_SITE = Label("SEDE", "K6")
_CLEANING_VERIFIED = Label("VERIFICADO POR/ CARGO", "B8")
_CLEANING_GRADED = Label("CALIFICADO POR/ CARGO", "B10")
_CLEANING_SCORE = Label("PORCENTAJE OBTENIDO", "I10")
_CLEANING_STOPS = ("SEDE", "PORCENTAJE")
_CLEANING_SECTIONS = {"administrativa": (15, 40), "operativa": (44, 89)}
_CLEANING_FIELDS = {"observacion": "J", "accion_mejora": "N"}
_CLEANING_DOSES = {
    "dosificacion_administrativa": Label("DOSIFICACIÓN EN AREAS ADMINISTRATIVAS", "A41"),
    "lavado_administrativa": Label(
        "FECHAS DE REALIZACIÓN LAVADO Y DESINFECCIÓN AREAS ADMIN", "A42"
    ),
    "dosificacion_operativa": Label("DOSIFICACIÓN EN AREAS OPERATIVAS", "A90"),
    "lavado_operativa": Label("FECHAS DE REALIZACIÓN LAVADO Y DESINFECCIÓN AREAS OPER", "A91"),
}


def _week_monday(value: Any) -> date | None:
    """The Monday of the week a sheet names: a date, or «6 al 12 de octubre de 2025»."""

    day = wb.parse_date(value)
    if day is None and not wb.blank(value):
        words = wb.norm(value)
        month = wb.parse_month(words)
        first = re.search(r"\b(\d{1,2})\b", words)
        if month and first and 1 <= int(first.group(1)) <= 31:
            try:
                day = date.fromisoformat(f"{month}-{int(first.group(1)):02d}")
            except ValueError:
                return None
    return day - timedelta(days=day.weekday()) if day else None


def _read_cleaning(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    by_day = wb.spread(
        ws,
        definition,
        _checklist_rows(ws, definition, _CLEANING_SECTIONS),
        _DAY_COLUMNS,
        "bien_mal",
        dict.fromkeys(_CLEANING_SECTIONS, _CLEANING_FIELDS),
        lambda raw: wb.choice(definition, "bien_mal", raw),
    )
    monday = _week_monday(wb.read_label(ws, _CLEANING_WEEK, _CLEANING_STOPS))
    verified = wb.text(wb.read_label(ws, _CLEANING_VERIFIED, _CLEANING_STOPS))
    graded = wb.text(wb.read_label(ws, _CLEANING_GRADED, _CLEANING_STOPS))
    doses = {key: wb.text(wb.read_label(ws, label)) for key, label in _CLEANING_DOSES.items()}
    return [
        ParsedInspection(
            sheet=ws.title,
            label=f"{ws.title} · {_DAYS[day]}",
            inspected_on=monday + timedelta(days=day) if monday else None,
            inspector_name=verified or graded,
            header={
                "sede": wb.text(wb.read_label(ws, _CLEANING_SITE)),
                "verificado_por": verified,
                "calificado_por": graded,
            },
            sections={
                **{key: answers.get(key, {}) for key in _CLEANING_SECTIONS},
                "dosificacion": doses,
            },
            day_offset=day,
        )
        for day, answers in sorted(by_day.items())
    ]


def _write_cleaning(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header, day = inspection.header, inspection.inspected_on
    monday = day - timedelta(days=day.weekday())
    week = f"{monday:%d/%m/%Y} al {monday + timedelta(days=6):%d/%m/%Y}"
    wb.write_label(ws, _CLEANING_WEEK, week)
    wb.write_label(ws, _CLEANING_SITE, header.get("sede"))
    wb.write_label(ws, _CLEANING_VERIFIED, header.get("verificado_por"))
    wb.write_label(ws, _CLEANING_GRADED, header.get("calificado_por"))
    wb.write_label(ws, _CLEANING_SCORE, wb.percentage(inspection))
    for key, rows in _checklist_rows(ws, definition, _CLEANING_SECTIONS).items():
        answers = inspection.sections.get(key, {})
        for item, row in rows.items():
            entry = answers.get(item, {})
            if "value" in entry:
                wb.put(ws, row, _DAY_COLUMNS[day.weekday()], int(entry["value"]))
            for field_key, column in _CLEANING_FIELDS.items():
                wb.put(ws, row, column, entry.get(field_key))
    doses = inspection.sections.get("dosificacion", {})
    for key, label in _CLEANING_DOSES.items():
        wb.write_label(ws, label, doses.get(key))


ENVIRONMENTAL_BINDINGS["P.32.F.01"] = Binding(
    "P.32.F.01", "VERIFICACIÓN LIMPIEZA Y DESINFECCIÓN", _read_cleaning, _write_cleaning
)

# P.32.F.02 Estado de baños ----------------------------------------------------------------------

_BATHROOMS = _Dated(
    site=Label("SEDE", "A6"),
    verified=Label("VERIFICADO POR/ CARGO", "A8"),
    date=Label("FECHA", "J8"),
)
_BATHROOM_ROWS = range(11, 31)
_BATHROOM_NOTES = Label("OBSERVACIONES", "A31", inline=True)
_BATHROOM_STATES = {
    "sanitario": "D",
    "lavamanos": "E",
    "gel": "F",
    "jabon": "G",
    "papel": "H",
    "toalla": "I",
}
_BATHROOM_TEXTS = {
    "nivel": "C",
    "realizado_por": "J",
    "observacion": "K",
    "accion_correctiva": "L",
}


def _read_bathrooms(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    rows = []
    for row in _BATHROOM_ROWS:
        entry: dict[str, Any] = {"hora": _clock(wb.value_at(ws, row, "B"))}
        for key, column in _BATHROOM_TEXTS.items():
            entry[key] = wb.text(wb.value_at(ws, row, column))
        for key, column in _BATHROOM_STATES.items():
            entry[key] = wb.choice(definition, "cumplimiento", wb.value_at(ws, row, column))
        if any(value is not None for value in entry.values()):
            rows.append((wb.parse_date(wb.value_at(ws, row, "A")), entry))
    return _by_date(ws, _BATHROOMS, "banos", rows, wb.text(wb.read_label(ws, _BATHROOM_NOTES)))


def _write_bathrooms(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    _write_dated(ws, _BATHROOMS, inspection)
    wb.write_label(ws, _BATHROOM_NOTES, inspection.observations)
    entries = inspection.sections.get("banos", [])
    for row, entry in zip(_BATHROOM_ROWS, entries, strict=False):
        wb.put(ws, row, "A", inspection.inspected_on)
        wb.put(ws, row, "B", entry.get("hora"))
        for key, column in _BATHROOM_TEXTS.items():
            wb.put(ws, row, column, entry.get(key))
        for key, column in _BATHROOM_STATES.items():
            if key in entry:
                wb.put(ws, row, column, int(entry[key]))
    wb.overflow(ws, definition, "banos", entries[len(_BATHROOM_ROWS) :])


ENVIRONMENTAL_BINDINGS["P.32.F.02"] = Binding(
    "P.32.F.02", "LIMPIEZA Y DESINFECCIÓN, ESTADO DE BAÑOS", _read_bathrooms, _write_bathrooms
)

# P.33.F.01 Control preventivo de plagas (a month: five weeks of seven days) ---------------------

_PESTS_MONTH = Label("MES DE", "A6")
_PESTS_YEAR = Label("DEL AÑO", "F6")
_PESTS_SITE = Label("SEDE", "J6")
_PESTS_VERIFIED = Label("VERIFICADO POR/ CARGO", "A8")
_PESTS_DATE = Label("FECHA", "J8")
_PESTS_GRADED = Label("CALIFICADO POR/ CARGO", "A10")
_PESTS_SCORE = Label("PORCENTAJE OBTENIDO", "J10")
_PESTS_STOPS = ("DEL AÑO", "SEDE", "FECHA", "PORCENTAJE")
# First item row of each week.
_PESTS_WEEKS = (15, 24, 33, 42, 51)
# «CUMPLIMIENTO» of each week.
_PESTS_COMPLIANCE = (23, 32, 41, 50, 58)
_PESTS_FIELDS = {"observacion": "J", "accion_mejora": "K"}


def _first_monday(month: date) -> date:
    """The Monday of the week that holds day 1: where the sheet's «SEMANA 1» starts."""

    first = month.replace(day=1)
    return first - timedelta(days=first.weekday())


def _pest_rows(definition: Definition, week: int) -> dict[str, dict[str, int]]:
    section = wb.checklist_section(definition, "control")
    return {"control": {item.key: _PESTS_WEEKS[week] + i for i, item in enumerate(section.items)}}


def _read_pests(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    year = wb.number(wb.read_label(ws, _PESTS_YEAR, _PESTS_STOPS))
    month = wb.month_start(
        wb.parse_month(wb.read_label(ws, _PESTS_MONTH, _PESTS_STOPS), int(year) if year else None)
    )
    verified = wb.text(wb.read_label(ws, _PESTS_VERIFIED, _PESTS_STOPS))
    graded = wb.text(wb.read_label(ws, _PESTS_GRADED, _PESTS_STOPS))
    site = wb.text(wb.read_label(ws, _PESTS_SITE))
    parsed = []
    for week in range(len(_PESTS_WEEKS)):
        by_day = wb.spread(
            ws,
            definition,
            _pest_rows(definition, week),
            _DAY_COLUMNS,
            "bien_mal",
            {"control": _PESTS_FIELDS},
            lambda raw: wb.choice(definition, "bien_mal", raw),
        )
        for day, answers in sorted(by_day.items()):
            inspected_on = None
            if month:
                last = month.replace(day=monthrange(month.year, month.month)[1])
                inspected_on = _first_monday(month) + timedelta(days=7 * week + day)
                # A mark on a day outside the month is of its nearest day.
                inspected_on = min(max(inspected_on, month), last)
            parsed.append(
                ParsedInspection(
                    sheet=ws.title,
                    label=f"{ws.title} · semana {week + 1} {_DAYS[day]}",
                    inspected_on=inspected_on,
                    inspector_name=verified or graded,
                    header={"sede": site, "verificado_por": verified, "calificado_por": graded},
                    sections=answers,
                    day_offset=7 * week + day,
                )
            )
    return parsed


def _write_pests(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    header, day = inspection.header, inspection.inspected_on
    wb.write_label(ws, _PESTS_MONTH, wb.month_name(f"{day:%Y-%m}", year=False))
    wb.write_label(ws, _PESTS_YEAR, day.year)
    wb.write_label(ws, _PESTS_SITE, header.get("sede"))
    wb.write_label(ws, _PESTS_VERIFIED, header.get("verificado_por"))
    wb.write_label(ws, _PESTS_DATE, day)
    wb.write_label(ws, _PESTS_GRADED, header.get("calificado_por"))
    wb.write_label(ws, _PESTS_SCORE, wb.percentage(inspection))
    week = (day - _first_monday(day)).days // 7
    column = _DAY_COLUMNS[day.weekday()]
    if week >= len(_PESTS_WEEKS):
        # The sheet has five weeks: the last days of a month that spans six go on the fifth.
        week = len(_PESTS_WEEKS) - 1
    answers = inspection.sections.get("control", {})
    for key, row in _pest_rows(definition, week)["control"].items():
        entry = answers.get(key, {})
        if "value" in entry:
            wb.put(ws, row, column, int(entry["value"]))
        for field_key, field_column in _PESTS_FIELDS.items():
            wb.put(ws, row, field_column, entry.get(field_key))
    wb.put(ws, _PESTS_COMPLIANCE[week], "C", wb.percentage(inspection))


ENVIRONMENTAL_BINDINGS["P.33.F.01"] = Binding(
    "P.33.F.01", "CONTROL PREVENTIVO DE PLAGAS", _read_pests, _write_pests
)

# Options printed with an abbreviation -----------------------------------------------------------


def _option_code(option: str) -> str:
    found = re.search(r"\(([^)]+)\)\s*$", option)
    return re.sub(r"[^a-z]", "", wb.norm(found.group(1))) if found else ""


def _options(definition: Definition, section: str, key: str) -> tuple[str, ...]:
    columns = wb.checklist_section(definition, section).columns
    return next(spec.options for spec in columns if spec.key == key)


def _matching(options: Sequence[str], value: Any) -> list[str]:
    """The options a cell may mean: by its text («Cartón»), or by its abbreviation («C»)."""

    if wb.blank(value):
        return []
    raw = wb.norm(value)
    for option in options:
        if raw in (wb.norm(option), wb.norm(option.split("(")[0])):
            return [option]
    code = re.sub(r"[^a-z]", "", raw)
    by_code = [option for option in options if code and _option_code(option) == code]
    if by_code:
        return by_code
    best = max(options, key=lambda option: wb.similar(option.split("(")[0], raw))
    return [best] if wb.similar(best.split("(")[0], raw) >= 0.8 else []


def _mark_after(value: Any, code: str) -> str | None:
    """What someone wrote on a box that is printed with ``code`` («AP X» → ``x``)."""

    if wb.blank(value):
        return None
    folded = re.sub(r"[^a-z0-9]", "", wb.norm(re.sub("[✓✔√☑]", "x", str(value))))
    printed = re.sub(r"[^a-z0-9]", "", wb.norm(code))
    return folded.removeprefix(printed) or None


# P.34.F.01 Aforo residuos no peligrosos (each entry takes two rows) -----------------------------

_WASTE = _Dated(
    site=Label("SEDE", "A6"),
    verified=Label("VERIFICADO POR/ CARGO", "A8"),
    date=Label("FECHA", "H8"),
)
_WASTE_ROWS = range(11, 33, 2)
# Classification -> row of the entry, column and what the box prints.
_WASTE_BOXES = {
    "Aprovechable (AP)": (0, "D", "AP"),
    "Orgánico aprovechable (OA)": (0, "E", "OA"),
    "No aprovechable (NA)": (1, "D", "NA"),
    "Cartucho / tóner (C/T)": (1, "E", "C/T"),
}
# When no box is ticked the residue says its classification.
_WASTE_BY_RESIDUE = {
    "Orgánicos (biodegradables)": "Orgánico aprovechable (OA)",
    "No aprovechable (NA)": "No aprovechable (NA)",
    "Escombros (ES)": "No aprovechable (NA)",
    "Tóner (T)": "Cartucho / tóner (C/T)",
    "Cartucho (CA)": "Cartucho / tóner (C/T)",
}


def _read_waste(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    areas = _options(definition, "residuos", "area")
    residues = _options(definition, "residuos", "residuo")
    rows = []
    for top in _WASTE_ROWS:
        ticked = [
            name
            for name, (offset, column, code) in _WASTE_BOXES.items()
            if _mark_after(wb.value_at(ws, top + offset, column), code) not in (None, "0", "no")
        ]
        entries = []
        # Some sheets were filled on every row, without leaving the two of the boxes together.
        for row in (top, top + 1):
            weight = wb.number(wb.value_at(ws, row, "F"))
            raw = wb.value_at(ws, row, "C")
            if weight is None and wb.blank(raw):
                continue
            residue = next(iter(_matching(residues, raw)), None)
            note = wb.text(wb.value_at(ws, row, "J"))
            if residue is None and wb.text(raw):
                note = " ".join(filter(None, [f"Residuo: {wb.text(raw)}", note]))
            entries.append(
                (
                    wb.parse_date(wb.value_at(ws, row, "A")),
                    {
                        "area": next(iter(_matching(areas, wb.value_at(ws, row, "B"))), None),
                        "residuo": residue,
                        "peso_kg": weight,
                        "unidades": wb.number(wb.value_at(ws, row, "G")),
                        "realizado_por": wb.text(wb.value_at(ws, row, "H")),
                        "recoge_por": wb.text(wb.value_at(ws, row, "I")),
                        "observacion": note,
                    },
                )
            )
        for _, entry in entries:
            if len(entries) == 1 and len(ticked) == 1:
                entry["clasificacion"] = ticked[0]
            elif entry["residuo"]:
                entry["clasificacion"] = _WASTE_BY_RESIDUE.get(
                    entry["residuo"], "Aprovechable (AP)"
                )
        rows.extend(entries)
    return _by_date(ws, _WASTE, "residuos", rows)


def _write_waste(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    _write_dated(ws, _WASTE, inspection)
    entries = inspection.sections.get("residuos", [])
    for top, entry in zip(_WASTE_ROWS, entries, strict=False):
        wb.put(ws, top, "A", inspection.inspected_on)
        for key, column in (
            ("area", "B"),
            ("residuo", "C"),
            ("peso_kg", "F"),
            ("unidades", "G"),
            ("realizado_por", "H"),
            ("recoge_por", "I"),
            ("observacion", "J"),
        ):
            wb.put(ws, top, column, entry.get(key))
        if entry.get("clasificacion") in _WASTE_BOXES:
            offset, column, code = _WASTE_BOXES[entry["clasificacion"]]
            wb.put(ws, top + offset, column, f"{code}: X")
    wb.overflow(ws, definition, "residuos", entries[len(_WASTE_ROWS) :])


ENVIRONMENTAL_BINDINGS["P.34.F.01"] = Binding(
    "P.34.F.01", "AFORO RESIDUOS NO PELIGROSOS", _read_waste, _write_waste
)

# P.34.F.02 Aforo residuos peligrosos ------------------------------------------------------------

_HAZARDOUS = _Dated(
    site=Label("SEDE", "A6"),
    verified=Label("VERIFICADO POR/ CARGO", "A8"),
    date=Label("FECHA", "G8"),
)
_HAZARDOUS_ROWS = range(11, 26)
_HAZARDOUS_NOTES = Label("OBSERVACIONES", "A26", inline=True)


def _hazardous_residue(options: Sequence[str], raw: Any, description: str | None) -> str | None:
    """The residue of a row. The sheet repeats abbreviations (BA is a battery or a bulb, PI is
    paint or cells): the description decides, and without a clue it stays unread."""

    found = _matching(options, raw)
    if len(found) < 2:
        return found[0] if found else None
    words = wb.norm(description or "")
    told = [option for option in found if wb.norm(option.split("(")[0]).split()[0][:5] in words]
    return told[0] if len(told) == 1 else None


def _read_hazardous(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    areas = _options(definition, "residuos", "area")
    residues = _options(definition, "residuos", "residuo")
    rows = []
    for row in _HAZARDOUS_ROWS:
        weight = wb.number(wb.value_at(ws, row, "F"))
        raw = wb.value_at(ws, row, "C")
        if weight is None and wb.blank(raw):
            continue
        description = wb.text(wb.value_at(ws, row, "D"))
        residue = _hazardous_residue(residues, raw, description)
        if residue is None and wb.text(raw):
            description = " ".join(filter(None, [f"Residuo: {wb.text(raw)}.", description]))
        entry = {
            "area": next(iter(_matching(areas, wb.value_at(ws, row, "B"))), None),
            "residuo": residue,
            "descripcion": description,
            "cantidad": wb.number(wb.value_at(ws, row, "E")),
            "peso_kg": weight,
            "realizado_por": wb.text(wb.value_at(ws, row, "G")),
            "recoge_por": wb.text(wb.value_at(ws, row, "I")),
        }
        rows.append((wb.parse_date(wb.value_at(ws, row, "A")), entry))
    return _by_date(ws, _HAZARDOUS, "residuos", rows, wb.text(wb.read_label(ws, _HAZARDOUS_NOTES)))


def _write_hazardous(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    _write_dated(ws, _HAZARDOUS, inspection)
    wb.write_label(ws, _HAZARDOUS_NOTES, inspection.observations)
    entries = inspection.sections.get("residuos", [])
    for row, entry in zip(_HAZARDOUS_ROWS, entries, strict=False):
        wb.put(ws, row, "A", inspection.inspected_on)
        for key, column in (
            ("area", "B"),
            ("residuo", "C"),
            ("descripcion", "D"),
            ("cantidad", "E"),
            ("peso_kg", "F"),
            ("realizado_por", "G"),
            ("recoge_por", "I"),
        ):
            wb.put(ws, row, column, entry.get(key))
    wb.overflow(ws, definition, "residuos", entries[len(_HAZARDOUS_ROWS) :])


ENVIRONMENTAL_BINDINGS["P.34.F.02"] = Binding(
    "P.34.F.02", "AFORO RESIDUOS PELIGROSOS", _read_hazardous, _write_hazardous
)

# P.35.F.02 Control limpieza de estibas y canastillas (each entry takes two rows) ----------------

_PALLETS = _Dated(
    site=Label("SEDE", "A6"),
    verified=Label("VERIFICADO POR/ CARGO", "A8"),
    date=Label("FECHA", "M8"),
)
_PALLET_ROWS = range(11, 31, 2)
_PALLET_NOTES = Label("OBSERVACIONES", "A31", inline=True)
# Field -> row of the entry, column and what the box prints.
_PALLET_BOXES = {
    "madera_logo": (0, "C", "LE"),
    "madera_codificacion": (1, "C", "CD"),
    "madera_tamano": (0, "D", "T"),
    "madera_clavos": (1, "D", "LCT"),
    "madera_listones": (0, "E", "LC"),
    "madera_plagas": (1, "E", "LPPOH"),
    "plastica_tamano": (0, "F", "T"),
    "plastica_polvo": (1, "F", "LPTO"),
    "plastica_rota": (0, "G", "VNRFPE"),
    "limpieza_aspirar": (0, "H", "AS"),
    "limpieza_trapear": (1, "H", "TS"),
    "limpieza_inferior": (0, "I", "LAI"),
    "limpieza_lateral": (1, "I", "LAL"),
    "sanitizacion_superficie": (0, "J", "CS"),
    "sanitizacion_inferior": (1, "J", "CAI"),
    "sanitizacion_lateral": (0, "K", "CAL"),
    "sanitizacion_enjuague": (1, "K", "EA"),
    "sanitizacion_secado": (0, "L", "SP"),
    "sanitizacion_desinfectante": (1, "L", "AD"),
}


def _pallet_answer(definition: Definition, value: Any, code: str) -> str | None:
    mark = _mark_after(value, code)
    if mark is None:
        return None
    if mark in ("0", "no"):
        return "NC"
    return wb.choice(definition, "c_nc_na", mark) or ("C" if wb.marked(mark) else None)


def _read_pallets(ws: Worksheet, definition: Definition) -> list[ParsedInspection]:
    areas = _options(definition, "lotes", "area")
    rows = []
    for top in _PALLET_ROWS:

        def cell(column: str, top: int = top) -> Any:
            """An entry's value, on either of its two rows."""

            value = wb.value_at(ws, top, column)
            return wb.value_at(ws, top + 1, column) if wb.blank(value) else value

        entry: dict[str, Any] = {
            key: _pallet_answer(definition, wb.value_at(ws, top + offset, column), code)
            for key, (offset, column, code) in _PALLET_BOXES.items()
        }
        entry |= {
            "area": next(iter(_matching(areas, cell("B"))), None),
            "cantidad": wb.number(cell("M")),
            "realizado_por": wb.text(cell("N")),
            "observacion": wb.text(cell("O")),
        }
        if any(value is not None for value in entry.values()):
            rows.append((wb.parse_date(cell("A")), entry))
    return _by_date(ws, _PALLETS, "lotes", rows, wb.text(wb.read_label(ws, _PALLET_NOTES)))


def _write_pallets(ws: Worksheet, definition: Definition, inspection: Inspection) -> None:
    _write_dated(ws, _PALLETS, inspection)
    wb.write_label(ws, _PALLET_NOTES, inspection.observations)
    entries = inspection.sections.get("lotes", [])
    for top, entry in zip(_PALLET_ROWS, entries, strict=False):
        wb.put(ws, top, "A", inspection.inspected_on)
        wb.put(ws, top, "B", entry.get("area"))
        for key, (offset, column, code) in _PALLET_BOXES.items():
            if entry.get(key):
                wb.put(ws, top + offset, column, f"{code}: {entry[key]}")
        wb.put(ws, top, "M", entry.get("cantidad"))
        wb.put(ws, top, "N", entry.get("realizado_por"))
        wb.put(ws, top, "O", entry.get("observacion"))
    wb.overflow(ws, definition, "lotes", entries[len(_PALLET_ROWS) :])


ENVIRONMENTAL_BINDINGS["P.35.F.02"] = Binding(
    "P.35.F.02", "CONTROL LIMPIEZA DE ESTIBAS", _read_pallets, _write_pallets
)


__all__ = ["ENVIRONMENTAL_BINDINGS"]
