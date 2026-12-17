"""The supplier margins file: the margin master's «Margen Proveedor» sheet and its template."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

import openpyxl
import pytest

from app.core.errors import InvalidInputError
from app.modules.margin_rules.domain.entities import SupplierMargin
from app.modules.margin_rules.infrastructure.suppliers_file import read_suppliers, template
from tests.modules.margin_rules.conftest import MARGIN_MANAGER, MARGIN_READER
from tests.modules.supplier_supports.conftest import person

D = Decimal
HEADER = [
    "Proveedor",
    "Margen Food Service",
    "Margen Mayoristas",
    "Margen Masivo Food",
    "Margen Market Apartadó",
    "Margen Salsamentarias",
    "Observación",
]


def workbook(rows, sheet="Margen Proveedor", extra_first=True) -> bytes:
    book = openpyxl.Workbook()
    if extra_first:
        book.active.title = "Maestro Productos"
        book.active.append(["Referencia", "Desc. item"])
        sheet_obj = book.create_sheet(sheet)
    else:
        sheet_obj = book.active
        sheet_obj.title = sheet
    sheet_obj.append(HEADER)
    for row in rows:
        sheet_obj.append(row)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_reads_margin_proveedor_sheet():
    content = workbook(
        [
            ["1 - 3M COLOMBIA S.A.", 0.2, 0.13, 0.2, 0.2, 0.18, None],
            ["233 - FAMILIA SANCELA", 18, "13 %", 15, None, 18, "Dispensadores 10%"],
        ]
    )

    result = read_suppliers("maestro.xlsx", content)

    assert result.issues == [] and result.conflicts == []
    first, familia = result.rows
    assert first.supplier_code == "1" and first.supplier_name == "3M COLOMBIA S.A."
    assert (first.food, first.mayoristas, first.masivo_food, first.market) == (
        D("0.2"),
        D("0.13"),
        D("0.2"),
        D("0.2"),
    )
    assert familia.mayoristas == D("0.13") and familia.market is None
    assert familia.note == "Dispensadores 10%"


def test_salsamentarias_ignored():
    content = workbook([["1 - 3M", 0.2, 0.13, 0.2, 0.2, "no es número", None]])

    result = read_suppliers("maestro.xlsx", content)

    assert result.issues == [] and len(result.rows) == 1


def test_repeated_code_first_row_wins_with_conflict():
    content = workbook(
        [
            ["443 - NUTRIMENTI DE COLOMBIA SAS", 0.18, 0.13, 0.15, 0.18, 0.18, None],
            ["443 - PRODUCTOS ALIMENTICIOS BARY S.A.", 0.18, 0.13, 0.15, 0.15, 0.18, None],
            ["822 - COLOMBOESPAÑOLA", 0.18, 0.13, 0.15, 0.18, 0.18, None],
            ["822 - GRALCO", 0.18, 0.13, 0.15, 0.18, 0.18, None],
        ]
    )

    result = read_suppliers("maestro.xlsx", content)

    assert [item.supplier_code for item in result.rows] == ["443", "822"]
    assert result.rows[0].market == D("0.18")
    assert result.conflicts == [
        "443: márgenes distintos en dos filas; se tomó la primera (NUTRIMENTI DE COLOMBIA SAS)"
    ]


def test_bad_value_is_issue():
    content = workbook([["1 - 3M", "veinte", 0.13, 0.2, 0.2, None, None], ["", 0.2]])

    result = read_suppliers("maestro.xlsx", content)

    assert result.rows == []
    assert result.issues == ["Fila 2 (1): Margen Food Service no es un margen válido"]


def test_first_sheet_when_there_is_no_margin_sheet():
    content = workbook([["8 - TEAM FOODS", 0.16, 0.14, 0.15, 0.15, None, None]], "Hoja1", False)

    assert read_suppliers("plantilla.xlsx", content).rows[0].supplier_code == "8"


def test_file_without_supplier_column_rejected():
    book = openpyxl.Workbook()
    book.active.append(["Referencia", "Margen"])
    buffer = BytesIO()
    book.save(buffer)

    with pytest.raises(InvalidInputError, match="Proveedor"):
        read_suppliers("x.xlsx", buffer.getvalue())


def test_template_round_trip():
    rows = [SupplierMargin("233", "FAMILIA SANCELA", D("0.18"), D("0.13"), D("0.15"), None)]

    content = template(rows, {"233": "FAMILIA SANCELA", "70": "BRINSA S.A."})

    result = read_suppliers("plantilla.xlsx", content)
    by_code = {item.supplier_code: item for item in result.rows}
    assert by_code["233"].food == D("0.18") and by_code["233"].market is None
    # A supplier without margins comes blank and reads as no margins.
    assert by_code["70"].food is None


async def test_import_previews_then_applies(margin_service, margin_repository):
    content = workbook(
        [
            ["233 - FAMILIA SANCELA", 0.18, 0.13, 0.15, 0.18, None, None],
            ["999 - NO EXISTE", 0.18, 0.13, 0.15, 0.18, None, None],
            # The template lists every supplier: a blank one is not loaded.
            ["70 - BRINSA S.A.", None, None, None, None, None, None],
        ]
    )
    manager = person(MARGIN_MANAGER)

    preview = await margin_service.import_suppliers(manager, "m.xlsx", content, apply=False)

    assert preview.applied is False and preview.recompute is None
    assert [item.supplier_code for item in preview.changes] == ["233"]
    assert preview.unknown_codes == ["999"]
    assert margin_repository.stored_suppliers == {}

    applied = await margin_service.import_suppliers(manager, "m.xlsx", content, apply=True)

    assert applied.applied is True and applied.recompute.changed == 2
    assert margin_repository.stored_suppliers["233"].updated_by == MARGIN_MANAGER
    assert "70" not in margin_repository.stored_suppliers
    again = await margin_service.import_suppliers(manager, "m.xlsx", content, apply=False)
    assert again.changes == [] and again.unchanged == 1
    with pytest.raises(Exception, match="gestiona"):
        await margin_service.import_suppliers(person(MARGIN_READER), "m.xlsx", content, False)
