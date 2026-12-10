"""The binding to the original sheets: what is written on a template reads back the same."""

from __future__ import annotations

from datetime import UTC, date, datetime
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.core.errors import InvalidInputError
from app.modules.sig_formats.domain.definition import check
from app.modules.sig_formats.domain.entities import Inspection
from app.modules.sig_formats.infrastructure.workbook import (
    OpenpyxlWorkbookCodec,
    parse_date,
    parse_month,
)
from tests.modules.sig_formats.conftest import FORMATS, load_definition
from tests.modules.sig_formats.samples import sample

codec = OpenpyxlWorkbookCodec()
# Header fields the original sheet has no place for.
NOT_ON_SHEET = {
    "P.26.F.01": {"sede"},
    "P.26.F.02": {"estado_botiquin"},
    "P.26.F.03": {"sede"},
    "P.26.F.06": {"sede"},
}
# A Wednesday: P.26.F.05 writes it in its column of the week.
INSPECTED_ON = date(2026, 12, 9)


def _inspection(code: str, version: str, inspected_on: date = INSPECTED_ON) -> Inspection:
    definition = load_definition(code, version)
    header, sections = sample(definition)
    checked = check(definition, header, sections)
    return Inspection(
        id=uuid4(),
        format_id=uuid4(),
        format_code=code,
        format_version_id=uuid4(),
        version=version,
        inspected_on=inspected_on,
        inspector_name="Ana Gómez",
        header=checked.header,
        sections=checked.sections,
        ok_count=checked.stats.ok,
        bad_count=checked.stats.bad,
        na_count=checked.stats.na,
        score=checked.stats.score,
        source="app",
        registered_by_id=uuid4(),
        registered_by_email="ana@jdh.com.co",
        registered_by_name="Ana Gómez",
        registered_at=datetime.now(UTC),
        observations="Sin novedad" if code in ("P.26.F.02", "P.26.F.03", "P.26.F.05") else None,
        number=7,
    )


@pytest.mark.parametrize(("code", "version"), [(code, v) for code, _, _, v in FORMATS])
def test_an_inspection_written_on_its_sheet_reads_back(code: str, version: str) -> None:
    definition = load_definition(code, version)
    inspection = _inspection(code, version)
    template = codec.bundled_template(code, version)
    assert template is not None

    filled = codec.write(code, definition, inspection, template)
    parsed = codec.read(code, definition, filled)

    assert len(parsed.inspections) == 1, parsed.issues
    item = parsed.inspections[0]
    again = check(definition, item.header, item.sections, strict=False)
    assert again.sections == inspection.sections
    expected = {k: v for k, v in inspection.header.items() if k not in NOT_ON_SHEET.get(code, ())}
    assert again.header == expected
    assert again.stats.score == inspection.score
    if code not in ("P.26.F.04",):
        assert item.inspected_on == INSPECTED_ON
    assert parsed.source_version == version.lstrip("0") or parsed.source_version == version


def test_an_empty_template_has_no_inspections() -> None:
    for code, _, _, version in FORMATS:
        definition = load_definition(code, version)
        parsed = codec.read(code, definition, codec.bundled_template(code, version))
        assert parsed.inspections == (), code


def test_a_monthly_sheet_gives_one_inspection_per_week() -> None:
    definition = load_definition("P.26.F.04", "02")
    workbook = load_workbook(BytesIO(codec.bundled_template("P.26.F.04", "02")))
    ws = workbook.active
    ws["C6"] = "Marzo 2025"
    ws["J6"] = "Bodega principal"
    ws["C8"] = "Laura Ruiz / Coordinadora"
    ws["C15"], ws["D15"], ws["E15"] = 1, 0, 1  # Pisos: weeks 1-3, wrong in week 2
    ws["H15"] = "Piso fisurado"
    ws["C37"] = 1
    output = BytesIO()
    workbook.save(output)

    parsed = codec.read("P.26.F.04", definition, output.getvalue())

    weeks = {item.header["semana"]: item for item in parsed.inspections}
    assert sorted(weeks) == ["1", "2", "3"]
    assert weeks["1"].inspected_on == date(2025, 3, 1)
    assert weeks["2"].inspected_on == date(2025, 3, 8)
    assert weeks["2"].sections["instalaciones"]["1_1"] == {
        "value": "0",
        "observacion": "Piso fisurado",
    }
    assert weeks["3"].sections["instalaciones"]["1_1"] == {"value": "1"}
    assert weeks["1"].sections["equipos"] == {"2_1": {"value": "1"}}
    assert weeks["1"].header["sede"] == "Bodega principal"
    assert weeks["1"].header["mes"] == "2025-03"


def test_a_weekly_forklift_sheet_gives_one_inspection_per_day_and_shift() -> None:
    definition = load_definition("P.26.F.05", "3")
    workbook = load_workbook(BytesIO(codec.bundled_template("P.26.F.05", "3")))
    ws = workbook.active
    ws["M8"] = datetime(2025, 6, 1)  # Sunday
    ws["X7"] = "SN-123"
    ws["L13"], ws["M13"] = 1, 0  # Monday, both shifts
    ws["Y17"] = "X"  # The extinguisher does not apply
    ws["L17"] = 1
    output = BytesIO()
    workbook.save(output)

    parsed = codec.read("P.26.F.05", definition, output.getvalue())

    assert [(i.inspected_on, i.header["turno"]) for i in parsed.inspections] == [
        (date(2025, 6, 2), "1er turno"),
        (date(2025, 6, 2), "2do turno"),
    ]
    first = parsed.inspections[0]
    assert first.sections["externa"]["alarma_reversa"] == {"value": "C"}
    assert first.sections["externa"]["extintor"] == {"value": "NA"}
    assert parsed.inspections[1].sections["externa"]["alarma_reversa"] == {"value": "NC"}
    assert first.header["serial"] == "SN-123"


def test_a_workbook_of_another_format_is_refused() -> None:
    definition = load_definition("P.26.F.01", "03")
    with pytest.raises(InvalidInputError):
        codec.read("P.26.F.01", definition, codec.bundled_template("P.26.F.07", "02"))
    with pytest.raises(InvalidInputError):
        codec.read("P.26.F.01", definition, b"not a workbook")


def test_dates_and_months_of_a_sheet() -> None:
    assert parse_date("05/03/2025") == date(2025, 3, 5)
    assert parse_date("  15 de marzo de 2025 ") == date(2025, 3, 15)
    assert parse_date(datetime(2025, 1, 2, 8)) == date(2025, 1, 2)
    assert parse_date("sin fecha") is None
    assert parse_month("MARZO 2025") == "2025-03"
    assert parse_month("03/2025") == "2025-03"
    assert parse_month("abril", year_hint=2024) == "2024-04"
    assert parse_month("abril") is None
