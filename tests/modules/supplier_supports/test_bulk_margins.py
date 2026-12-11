"""How the bulk load reads the margins (Daniel, 2026-12-07): always in points, except a cell
Excel formats as a percentage, which already holds the fraction. «-0,5» used to be -50 %."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import openpyxl
import pytest

from app.modules.supplier_supports.application import cells
from app.modules.supplier_supports.infrastructure.bulk_file import template_workbook

HEADER = [
    "Clase apoyo",
    "Tipo apoyo",
    "Unidad valor",
    "NIT Cliente",
    "SKU JDH",
    "Fecha Inicio",
    "Margen garantizado",
    "Margen mínimo garantizado proveedor",
]
ROW = ["Apoyo táctico", "% Margen Garantizado", "Unidad", 800116299, 1128, date(2026, 7, 1)]


def xlsx(header: list[str], *rows: list[object], percent_columns: tuple[int, ...] = ()) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Apoyos"
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    for column in percent_columns:
        for row_number in range(2, len(rows) + 2):
            sheet.cell(row=row_number, column=column).number_format = "0.00%"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


async def load(bulk, manager, content: bytes, **kwargs):
    return await bulk.load(manager, "apoyos.xlsx", content, supplier_code="233", **kwargs)


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        (0.5, Decimal("0.005")),
        ("0,5", Decimal("0.005")),
        (-0.5, Decimal("-0.005")),
        ("-0,5", Decimal("-0.005")),
        ("-5 %", Decimal("-0.05")),
        (0, Decimal("0")),
        (13, Decimal("0.13")),
    ],
)
async def test_a_typed_margin_is_in_points(bulk, repo, manager, typed, expected) -> None:
    # 0,5 was read as 50 % (and blocked as above the guaranteed margin); -0,5 as -50 %, silently.
    report = await load(bulk, manager, xlsx(HEADER, [*ROW, 18, typed]), apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert saved.data.target_margin_pct == Decimal("0.18")
    assert saved.data.supplier_min_margin_pct == expected


async def test_a_percentage_cell_is_read_as_it_shows(bulk, repo, manager) -> None:
    # A cell formatted 0.00 % that shows 0,50 % holds 0.005; 18,00 % holds 0.18.
    content = xlsx(HEADER, [*ROW, 0.18, -0.005], percent_columns=(7, 8))

    report = await load(bulk, manager, content, apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert saved.data.target_margin_pct == Decimal("0.18")
    assert saved.data.supplier_min_margin_pct == Decimal("-0.005")


async def test_a_margin_out_of_range_says_how_to_write_it(bulk, manager) -> None:
    report = await load(bulk, manager, xlsx(HEADER, [*ROW, 18, -150]))

    assert report.blocked
    assert report.errors[0].field == "supplier_min_margin_pct"
    assert "Se escribe en puntos: 15 = 15 %" in report.errors[0].message


@pytest.mark.parametrize(
    ("guaranteed", "minimum"),
    [
        ("Margen garantizado (%)", "Margen Mínimo Garantizado Proveedor (%)"),
        ("% Margen garantizado", "% Margen mínimo garantizado proveedor"),
    ],
)
async def test_headers_with_a_percent_sign_are_recognized(
    bulk, repo, manager, guaranteed, minimum
) -> None:
    header = [*HEADER[:6], guaranteed, minimum]

    report = await load(bulk, manager, xlsx(header, [*ROW, 18, "-0,5"]), apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert (saved.data.target_margin_pct, saved.data.supplier_min_margin_pct) == (
        Decimal("0.18"),
        Decimal("-0.005"),
    )


async def test_a_margen_minimo_column_is_the_suppliers_minimum_of_a_guaranteed_margin(
    bulk, repo, manager
) -> None:
    header = [*HEADER[:7], "Margen mínimo"]

    report = await load(bulk, manager, xlsx(header, [*ROW, 18, 2]), apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert saved.data.supplier_min_margin_pct == Decimal("0.02")
    assert saved.data.min_margin_pct is None


async def test_with_its_own_column_the_exception_is_a_real_jdh_exception(
    bulk, repo, manager
) -> None:
    # Any type may carry a JDH exception (2026-12-07): the old-file stand-in (the guaranteed
    # margin in the Excepción column) applies only to a file without «Margen garantizado».
    header = [*HEADER[:6], "Excepción margen mínimo autorizado JDH", *HEADER[6:]]

    blank = await load(bulk, manager, xlsx(header, [*ROW, 9, None, 2]))

    # Without the guaranteed margin (the «Valor apoyo» since 2026-12-10) the row fails.
    assert blank.blocked and blank.errors[0].field == "supplier_value"

    report = await load(bulk, manager, xlsx(header, [*ROW, 9, 18, 2]), apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert (
        saved.data.supported_margin_pct,
        saved.data.target_margin_pct,
        saved.data.supplier_min_margin_pct,
    ) == (Decimal("0.09"), Decimal("0.18"), Decimal("0.02"))


async def test_with_the_suppliers_column_a_margen_minimo_column_is_not_moved(
    bulk, repo, manager
) -> None:
    header = [*HEADER, "Margen mínimo"]

    report = await load(bulk, manager, xlsx(header, [*ROW, 18, None, 2]), apply=True)

    # The supplier's minimum is optional (2026-12-10): blank, the general one applies, and
    # the «Margen mínimo» column is not taken as the supplier's.
    assert report.errors == []
    (saved,) = repo.items.values()
    assert saved.data.supplier_min_margin_pct is None
    assert saved.data.min_margin_pct == Decimal("0.02")


async def test_the_download_with_data_carries_the_guaranteed_margin(bulk, repo, manager) -> None:
    await load(bulk, manager, xlsx(HEADER, [*ROW, 18, "-0,5"]), apply=True)
    rows = await bulk.export_rows(manager, "233")
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(rows=rows, validation=True)))
    sheet = book["Apoyos"]
    headers = [cell.value for cell in sheet[1]]
    # The guaranteed margin goes in the «Valor apoyo» (2026-12-10); its own column is gone.
    assert "Margen garantizado óptimo" not in headers
    guaranteed = sheet.cell(row=2, column=headers.index("Valor apoyo") + 1)
    minimum = sheet.cell(row=2, column=headers.index("Margen mínimo garantizado proveedor") + 1)
    assert guaranteed.value == 0.18
    assert (minimum.value, minimum.number_format) == (-0.005, "0.00%")
    # The row comes back with another start date: it creates a support, and its margins read
    # as the cells show them (it used to fail for lack of the guaranteed margin).
    sheet.cell(row=2, column=headers.index("Fecha Inicio") + 1, value=date(2027, 1, 1))
    sheet.cell(row=2, column=headers.index("Validación") + 1, value="Sí")
    buffer = io.BytesIO()
    book.save(buffer)

    report = await bulk.load(
        manager,
        "validado.xlsx",
        buffer.getvalue(),
        supplier_code="233",
        apply=True,
        on_overlap="vencer_anterior",
    )

    assert report.errors == [] and report.to_create == 1
    created = next(item for item in repo.items.values() if item.data.valid_from == date(2027, 1, 1))
    assert created.data.target_margin_pct == Decimal("0.18")
    assert created.data.supplier_value == Decimal("0.18")
    assert created.data.supplier_min_margin_pct == Decimal("-0.005")


def test_the_cell_readers() -> None:
    assert cells.margin(cells.PercentCell(0.005)) == Decimal("0.005")
    assert cells.margin("0,5 %") == Decimal("0.005")
    # The other percentages keep their reading; a percentage cell of 100 % is 1, not 0,01.
    assert cells.percent(0.05) == Decimal("0.05") and cells.percent(5) == Decimal("0.05")
    assert cells.percent(cells.PercentCell(1.0)) == Decimal("1")
    with pytest.raises(ValueError, match="margen fuera de rango"):
        cells.margin(100)


@pytest.mark.parametrize(
    "options",
    [{}, {"full": True}, {"full": True, "groups": True, "validation": True}],
)
def test_every_check_of_the_template_fits_excel(options) -> None:
    # Excel drops a data validation whose message passes 255 characters (title, 32) and asks to
    # «repair» the file (carga-apoyos, 2026-12-11: the supplier's minimum said 267).
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(**options)))
    sheet = book.worksheets[0]
    checks = sheet.data_validations.dataValidation

    assert checks
    for check in checks:
        assert len(check.error or "") <= 255 and len(check.errorTitle or "") <= 32
        assert len(check.prompt or "") <= 255 and len(check.promptTitle or "") <= 32
        assert len(check.formula1 or "") <= 255
