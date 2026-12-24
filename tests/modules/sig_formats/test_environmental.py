"""Ambiental's formats: their binding to the original sheets and who sees them."""

from __future__ import annotations

from datetime import date, datetime, time
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from app.core.errors import ForbiddenError
from app.modules.sig_formats.application.service import InspectionInput, Upload
from app.modules.sig_formats.domain.definition import check
from app.modules.sig_formats.domain.ports import InspectionFilters
from app.modules.sig_formats.infrastructure.bindings import ALL_BINDINGS
from app.modules.sig_formats.infrastructure.workbook import OpenpyxlWorkbookCodec, put
from tests.modules.sig_formats.conftest import (
    ENVIRONMENTAL_FORMATS,
    ENVIRONMENTAL_INSPECTOR,
    ENVIRONMENTAL_LEADER,
    FORMATS,
    INSPECTED_ON,
    OPERATOR,
    SST_LEADER,
    TODAY,
    build_inspection,
    load_definition,
    person,
)
from tests.modules.sig_formats.samples import sample

codec = OpenpyxlWorkbookCodec(ALL_BINDINGS)


def _filled(code: str, version: str, cells: dict[str, Any]) -> bytes:
    """The original sheet with some cells written by hand."""

    workbook = load_workbook(BytesIO(codec.bundled_template(code, version)))
    for cell, value in cells.items():
        row, column = coordinate_to_tuple(cell)
        put(workbook.active, row, column, value)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _read(code: str, version: str, cells: dict[str, Any]):
    parsed = codec.read(code, load_definition(code, version), _filled(code, version, cells))
    return parsed.inspections


@pytest.mark.parametrize(
    ("code", "version"),
    [(row[0], row[3]) for row in ENVIRONMENTAL_FORMATS if row[0] in ALL_BINDINGS],
)
def test_an_inspection_written_on_its_sheet_reads_back(code: str, version: str) -> None:
    definition = load_definition(code, version)
    inspection = build_inspection(code, version)
    template = codec.bundled_template(code, version)
    assert codec.read(code, definition, template).inspections == ()

    parsed = codec.read(code, definition, codec.write(code, definition, inspection, template))

    assert len(parsed.inspections) == 1, parsed.issues
    item = parsed.inspections[0]
    again = check(definition, item.header, item.sections, strict=False)
    assert again.sections == inspection.sections
    assert again.header == inspection.header
    assert item.inspected_on == INSPECTED_ON
    assert parsed.source_version == version


async def test_the_formats_of_ambiental_are_only_seen_from_ambiental(service) -> None:
    async def codes(email: str, area: str | None = None) -> set[str]:
        return {fmt.code for fmt, _ in await service.list_formats(person(email), area)}

    environmental = {row[0] for row in ENVIRONMENTAL_FORMATS}
    safety = {row[0] for row in FORMATS}
    assert await codes(ENVIRONMENTAL_LEADER) == environmental
    assert await codes(SST_LEADER) == safety
    # An area without formats of its own fills SST's, never Ambiental's.
    assert await codes(OPERATOR) == safety
    with pytest.raises(ForbiddenError):
        await service.get_format(person(SST_LEADER), "inspeccion-ambiental")
    with pytest.raises(ForbiddenError):
        await service.get_format(person(ENVIRONMENTAL_LEADER), "extintores")

    admin = person("admin@jdh.com.co", admin=True)
    assert {fmt.code for fmt, _ in await service.list_formats(admin)} == environmental | safety
    assert {fmt.code for fmt, _ in await service.list_formats(admin, "ambiental")} == environmental
    assert {fmt.code for fmt, _ in await service.list_formats(admin, "sst")} == safety
    assert (await service.permissions(person(ENVIRONMENTAL_LEADER), "ambiental")).can_manage
    assert not (await service.permissions(person(ENVIRONMENTAL_LEADER), "sst")).can_read


async def test_an_environmental_inspection_stays_in_its_area(service) -> None:
    header, sections = sample(load_definition("P.26.F.09", "01"))
    command = InspectionInput(inspected_on=TODAY, header=header, sections=sections)
    with pytest.raises(ForbiddenError):
        await service.register(person(SST_LEADER), "inspeccion-ambiental", command)
    stored = await service.register(
        person(ENVIRONMENTAL_INSPECTOR), "inspeccion-ambiental", command
    )
    assert stored.consecutive == "P.26.F.09-00001"
    with pytest.raises(ForbiddenError):
        await service.get_inspection(person(SST_LEADER), stored.id)
    with pytest.raises(ForbiddenError):
        await service.void(person(SST_LEADER), stored.id, "No es de SST")
    everything = InspectionFilters()
    assert (await service.list_inspections(person(SST_LEADER), None, everything)).total == 0
    mine = await service.list_inspections(person(ENVIRONMENTAL_LEADER), None, everything)
    assert mine.total == 1


def test_the_ones_and_zeros_of_the_environmental_sheet() -> None:
    (item,) = _read("P.26.F.09", "01", {"D14": 1, "C15": 0, "E16": "X", "C17": "X", "D29": "✓"})
    assert {k: v["value"] for k, v in item.sections["residuos"].items()} == {
        "1_1": "C",
        "1_2": "NC",
        "1_3": "NA",
        "1_4": "NC",
    }
    assert item.sections["agua"] == {"2_1": {"value": "C"}}


def test_a_monthly_chlorine_sheet_gives_one_record_per_date() -> None:
    first, second = _read(
        "P.31.F.01",
        "01",
        {
            "C7": "Funza",
            "G7": "Laura Ruiz",
            "B10": "Cocina",
            "E10": datetime(2025, 3, 3),
            "F10": time(8, 15),
            "G10": 0.8,
            "H10": 7.1,
            "I10": "X",
            "B11": "Baño",
            "F11": "2:30 pm",
            "G11": "0,1",
            "J11": "X",
            "B12": "Cocina",
            "E12": "04/03/2025",
            "G12": 1.2,
            "I12": 1,
        },
    )
    assert (first.inspected_on, second.inspected_on) == (date(2025, 3, 3), date(2025, 3, 4))
    assert first.header == {"sede": "Funza", "verificado_por": "Laura Ruiz"}
    assert [row["hora"] for row in first.sections["tomas"]] == ["08:15", "14:30"]
    assert [row["cloro"] for row in first.sections["tomas"]] == [0.8, 0.1]
    assert [row["cumple"] for row in first.sections["tomas"]] == ["C", "NC"]


@pytest.mark.parametrize("week", ["06/10/2025 al 12/10/2025", "6 al 12 de octubre de 2025"])
def test_a_weekly_cleaning_sheet_gives_one_record_per_day(week: str) -> None:
    monday, wednesday = _read(
        "P.32.F.01", "02", {"D6": week, "C15": 1, "E15": 0, "J15": "Vidrios sucios", "E44": 1}
    )
    assert (monday.inspected_on, wednesday.inspected_on) == (date(2025, 10, 6), date(2025, 10, 8))
    assert monday.sections["administrativa"] == {"1_1": {"value": "1"}}
    assert wednesday.sections["administrativa"] == {
        "1_1": {"value": "0", "observacion": "Vidrios sucios"}
    }
    assert wednesday.sections["operativa"] == {"2_1": {"value": "1"}}


async def test_a_week_without_date_takes_each_day_from_the_first_one(service) -> None:
    upload = Upload("semana.xlsx", _filled("P.32.F.01", "02", {"C15": 1, "E15": 1}))
    preview = await service.preview_import(
        person(ENVIRONMENTAL_LEADER), "limpieza-desinfeccion", upload, date(2025, 10, 6)
    )
    assert [row.inspected_on for row in preview.rows] == [date(2025, 10, 6), date(2025, 10, 8)]


def test_a_bathroom_that_partly_complies_is_a_finding() -> None:
    (item,) = _read(
        "P.32.F.02",
        "02",
        {"A11": "05-03-2025", "B11": "07:00", "C11": 2, "D11": 1, "E11": 2, "F11": 0},
    )
    definition = load_definition("P.32.F.02", "02")
    checked = check(definition, item.header, item.sections, strict=False)
    assert item.inspected_on == date(2025, 3, 5)
    assert checked.sections["banos"] == [
        {"hora": "07:00", "nivel": "2", "sanitario": "1", "lavamanos": "2", "gel": "0"}
    ]
    assert (checked.stats.ok, checked.stats.bad) == (1, 2)


def test_the_weeks_of_the_pest_sheet_are_those_of_the_calendar() -> None:
    # August 2025 starts on a Friday: Monday of week 2 is the 4th.
    friday, monday = _read(
        "P.33.F.01", "02", {"B6": "Agosto", "H6": 2025, "G15": 1, "C24": 0, "J24": "Rota"}
    )
    assert (friday.inspected_on, monday.inspected_on) == (date(2025, 8, 1), date(2025, 8, 4))
    assert monday.sections["control"] == {"rejillas": {"value": "0", "observacion": "Rota"}}
    # A mark on a day before the 1st is of the 1st.
    (early,) = _read("P.33.F.01", "02", {"B6": "Agosto 2025", "C15": 1})
    assert early.inspected_on == date(2025, 8, 1)


def test_a_waste_sheet_reads_its_abbreviations_and_ticked_boxes() -> None:
    (item,) = _read(
        "P.34.F.01",
        "02",
        {
            "A11": datetime(2025, 9, 2),
            "B11": "A",
            "C11": "C",
            "F11": 12.5,
            "D11": "AP X",
            # Nothing ticked: the residue tells the classification.
            "B13": "Cafetería",
            "C13": "NA",
            "F13": "3,2 kg",
            "C15": "T",
            "F15": 1,
        },
    )
    rows = item.sections["residuos"]
    assert [row["residuo"] for row in rows] == [
        "Cartón (C)",
        "No aprovechable (NA)",
        "Tóner (T)",
    ]
    assert [row["clasificacion"] for row in rows] == [
        "Aprovechable (AP)",
        "No aprovechable (NA)",
        "Cartucho / tóner (C/T)",
    ]
    assert [row["peso_kg"] for row in rows] == [12.5, 3.2, 1.0]
    assert rows[0]["area"] == "Almacenamiento (A)" and rows[1]["area"] == "Cafetería (C)"


def test_the_repeated_abbreviations_of_hazardous_waste_need_the_description() -> None:
    (item,) = _read(
        "P.34.F.02",
        "02",
        {
            "A11": datetime(2025, 9, 2),
            "C11": "PI",
            "D11": "Pilas AA",
            "F11": 0.4,
            "C12": "PI",
            "D12": "Caja",
            "F12": 2,
            "C13": "RB",
            "F13": 1,
        },
    )
    rows = item.sections["residuos"]
    assert rows[0]["residuo"] == "Pilas (PI)"
    assert "residuo" not in rows[1] and rows[1]["descripcion"] == "Residuo: PI. Caja"
    assert rows[2]["residuo"] == "Residuos del botiquín (RB)"


def test_the_boxes_of_the_pallet_sheet() -> None:
    (item,) = _read(
        "P.35.F.02",
        "02",
        {"A11": datetime(2026, 2, 3), "C11": "LE X", "D11": "X", "C12": "CD 0", "M11": 40},
    )
    assert item.sections["lotes"] == [
        {
            "madera_logo": "C",
            "madera_tamano": "C",
            "madera_codificacion": "NC",
            "cantidad": 40.0,
        }
    ]
