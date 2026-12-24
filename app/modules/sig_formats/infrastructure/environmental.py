"""The bindings of Ambiental's formats to their original Excel sheets.

Same rules as ``workbook``: labels are looked for at their cell and then anywhere, and what is
written on a template reads back the same. The sheets that keep a list of dated rows (aforos,
baños, cloro) give one inspection per date; the weekly and monthly ones, one per day with answers.
"""

from __future__ import annotations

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


__all__ = ["ENVIRONMENTAL_BINDINGS"]
