"""P.34.F.03: the indicator that P.34.F.01 and P.34.F.02 feed."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.sig_formats.application.service import IndicatorPeriod, InspectionInput
from app.modules.sig_formats.domain import indicator as ind
from app.modules.sig_formats.domain.indicator import Weighing, build_indicator, weighings
from app.modules.sig_formats.infrastructure.indicator_workbook import write_indicator
from app.modules.sig_formats.infrastructure.workbook import OpenpyxlWorkbookCodec
from tests.modules.sig_formats.conftest import (
    ENVIRONMENTAL_INSPECTOR,
    ENVIRONMENTAL_LEADER,
    SST_LEADER,
    load_definition,
    person,
)

SLUG = "indicador-residuos"
YEAR = IndicatorPeriod(date(2026, 1, 1), date(2026, 12, 31))


def _residue(residue: str, kg: float, classification: str | None = None, area="Recibo (R)") -> dict:
    row = {"area": area, "residuo": residue, "peso_kg": kg, "realizado_por": "Ana"}
    if classification:
        return {**row, "clasificacion": classification}
    return {**row, "descripcion": "Detalle"}


async def _weigh(service, slug: str, day: date, rows: list[dict], site="Funza"):
    return await service.register(
        person(ENVIRONMENTAL_INSPECTOR),
        slug,
        InspectionInput(
            inspected_on=day,
            header={"sede": site, "verificado_por": "Ana"},
            sections={"residuos": rows},
        ),
    )


async def _some_weighings(service):
    await _weigh(
        service,
        "residuos-no-peligrosos",
        date(2026, 3, 2),
        [
            _residue("Cartón (C)", 60, "Aprovechable (AP)"),
            _residue("No aprovechable (NA)", 10, "No aprovechable (NA)"),
            _residue("Orgánicos (biodegradables)", 5, "Orgánico aprovechable (OA)"),
            _residue("Tóner (T)", 5, "Cartucho / tóner (C/T)"),
        ],
    )
    return await _weigh(
        service,
        "residuos-peligrosos",
        date(2026, 3, 2),
        [
            _residue("Residuos del botiquín (RB)", 4),
            _residue("Aceites (ACE)", 6),
            _residue("Pilas (PI)", 10),
        ],
    )


async def test_both_weighings_feed_the_indicator(service) -> None:
    await _some_weighings(service)

    report = await service.indicator(person(ENVIRONMENTAL_LEADER), SLUG, YEAR)

    totals = report.indicator.totals
    assert totals.total == 100
    # Organics and tóner go with the not recyclable, as the sheet.
    assert (totals.recycling, totals.landfill) == (Decimal("60.00"), Decimal("20.00"))
    assert (totals.incineration, totals.other_system) == (Decimal("4.00"), Decimal("10.00"))
    # Químicos líquidos add to the total and to no indicator.
    assert totals.without_indicator == Decimal("6.00")
    assert [(fmt.code, count) for fmt, count in report.sources] == [
        ("P.34.F.01", 1),
        ("P.34.F.02", 1),
    ]
    # One row for the date, site and area, whatever format it came from.
    (row,) = report.indicator.rows
    assert (row.day, row.site, row.area) == (date(2026, 3, 2), "Funza", "Recibo (R)")
    assert row.residues[ind.NOT_RECYCLABLE] == ("No aprovechable (NA)", "Tóner (T)")


async def test_a_voided_weighing_leaves_the_indicator_and_the_period_filters(service) -> None:
    leader = person(ENVIRONMENTAL_LEADER)
    hazardous = await _some_weighings(service)
    await _weigh(
        service,
        "residuos-no-peligrosos",
        date(2026, 4, 1),
        [_residue("Papel (P)", 300, "Aprovechable (AP)")],
        site="Bogotá",
    )
    report = await service.indicator(leader, SLUG, YEAR)
    assert [month for month, _ in report.indicator.months] == ["2026-03", "2026-04"]
    # Over the kg of the period (360 of 400), not the average of 60 % and 100 %.
    assert report.indicator.totals.recycling == Decimal("90.00")

    await service.void(leader, hazardous.id, "Pesaje repetido")
    assert (await service.indicator(leader, SLUG, YEAR)).indicator.totals.total == 380
    march = IndicatorPeriod(date(2026, 3, 1), date(2026, 3, 31))
    assert (await service.indicator(leader, SLUG, march)).indicator.totals.total == 80
    site = IndicatorPeriod(YEAR.date_from, YEAR.date_to, "Bogotá")
    assert (await service.indicator(leader, SLUG, site)).indicator.totals.total == 300


async def test_the_indicator_is_not_filled_and_only_ambiental_sees_it(service) -> None:
    with pytest.raises(InvalidInputError, match="se calcula con P.34.F.01 y P.34.F.02"):
        await _weigh(service, SLUG, date(2026, 3, 2), [])
    with pytest.raises(InvalidInputError, match="mínimo 0"):
        await _weigh(
            service,
            "residuos-peligrosos",
            date(2026, 3, 2),
            [_residue("Pilas (PI)", -1)],
        )
    with pytest.raises(ForbiddenError):
        await service.indicator(person(SST_LEADER), SLUG, YEAR)
    leader = person(ENVIRONMENTAL_LEADER)
    with pytest.raises(NotFoundError, match="no es un indicador"):
        await service.indicator(leader, "residuos-peligrosos", YEAR)
    with pytest.raises(InvalidInputError):
        await service.indicator(leader, SLUG, IndicatorPeriod(YEAR.date_to, YEAR.date_from))
    empty = await service.indicator(leader, SLUG, IndicatorPeriod())
    assert empty.date_from == date(2026, 1, 1)
    assert empty.indicator.totals.total == 0 and empty.indicator.totals.recycling is None


async def test_the_indicator_prints_on_its_original_sheet(service) -> None:
    await _some_weighings(service)

    content, name = await service.export_indicator(person(ENVIRONMENTAL_LEADER), SLUG, YEAR)

    assert name.startswith("P.34.F.03 Indicador de residuos 2026-01-01")
    sheet = load_workbook(BytesIO(content)).worksheets[0]
    assert sheet["V2"].value == "Código: P.34.F.03"
    assert sheet["A14"].value == datetime(2026, 3, 2) and sheet["C14"].value == "Funza"
    assert sheet["E14"].value == "Cartón (C)"
    assert [sheet[f"{column}14"].value for column in "FILOQ"] == [60, 20, 4, 6, 10]
    # The sheet's own formulas stay on the lines used, and the rest is empty.
    assert sheet["S14"].value == "=J14+L14+R14" and sheet["U14"].value == "=F14/S14"
    assert sheet["A15"].value is None and sheet["U15"].value is None
    assert sheet["F380"].value == "=SUM(F14:F379)" and sheet["U380"].value == "=F380/S380"


def _days(count: int, areas: int = 1, sites: int = 1) -> list[Weighing]:
    return [
        Weighing(date(2026, 1, 1) + timedelta(d), f"S{s}", f"A{a}", "Papel (P)", "aprovechable", 1)
        for d in range(count)
        for s in range(sites)
        for a in range(areas)
    ]


def test_more_lines_than_the_sheet_go_one_per_day_or_ask_for_less() -> None:
    template = OpenpyxlWorkbookCodec().bundled_template("P.34.F.03", "01")
    rows = build_indicator(_days(200, areas=2)).rows
    sheet = load_workbook(BytesIO(write_indicator(template, rows))).worksheets[0]
    assert sheet["D14"].value == "A0, A1" and sheet["F14"].value == 2
    assert sheet["A213"].value is not None and sheet["A214"].value is None
    with pytest.raises(InvalidInputError, match="por sede"):
        write_indicator(template, build_indicator(_days(200, sites=2)).rows)


def test_every_option_of_the_forms_has_a_category() -> None:
    def options(code: str, column: str) -> tuple[str, ...]:
        section = load_definition(code, "02").section("residuos")
        return next(spec.options for spec in section.columns if spec.key == column)

    rows = [{"clasificacion": o, "peso_kg": 1} for o in options("P.34.F.01", "clasificacion")]
    found = weighings("P.34.F.01", date(2026, 1, 1), None, {"residuos": rows})
    rows = [{"residuo": o, "peso_kg": 1} for o in options("P.34.F.02", "residuo")]
    found += weighings("P.34.F.02", date(2026, 1, 1), None, {"residuos": rows})
    assert all(item.category in ind.CATEGORIES for item in found)
    # A historical row without its residue is told apart, never lost in a category.
    unknown = weighings("P.34.F.02", date(2026, 1, 1), None, {"residuos": [{"peso_kg": 2.5}]})
    result = build_indicator(unknown)
    assert result.unclassified_kg == Decimal("2.5") and result.totals.total == 0
