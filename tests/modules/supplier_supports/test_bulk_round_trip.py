"""A supplier's supports downloaded, edited and uploaded again (2026-12-22): the «ID apoyo» column
tells each support whatever its dates say, and the scope columns are lists of the master."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import uuid4

import openpyxl
import pytest

from app.core.errors import ForbiddenError
from app.modules.supplier_supports.infrastructure.bulk_file import template_workbook
from tests.modules.supplier_supports.conftest import FakeScopeOptions, person

BAKERIES = "PANADERIAS, REPOSTERIAS Y HELADERIAS"
OPTIONS = {
    "regionals": ["ANTIOQUIA", "BARRANQUILLA", "CENTRO", "COSTA", "OCCIDENTE", "ORIENTE"],
    "business_units": ["ACO URABA", "FOOD SERVICE", "RETAIL"],
    "channels": ["HOTELES Y CLUBES", BAKERIES, "RESTAURANTES", "VENDING MACHINE DE CAFÉ"],
}
HEADER = (
    "Clase apoyo,Tipo apoyo,Valor apoyo,Unidad valor,Excepción margen mínimo autorizado JDH,"
    "Fecha Inicio,Fecha Fin,NIT,SKU JDH\n"
)
ROWS = (
    "Apoyo táctico,% Apoyo en Costo,5%,Unidad,,01/07/2026,31/12/2026,800116299,1128\n"
    "Apoyo táctico,$ Costo Apoyado,3000,Caja,12%,01/07/2026,,800116299,8749\n"
    "Excepción margen JDH,Margen mínimo autorizado,,,6%,01/07/2026,,800116299,3474\n"
)


@pytest.fixture
def service_with_lists(service):
    service.scope_options = FakeScopeOptions(OPTIONS)
    return service


@pytest.fixture
async def stored(bulk, repo, manager, service_with_lists) -> dict[str, Any]:
    """The three supports of the file, by SKU."""

    content = (HEADER + ROWS).encode("utf-8")
    report = await bulk.load(manager, "a.csv", content, supplier_code="233", apply=True)
    assert report.errors == []
    return {item.data.product_sku: item for item in repo.items.values()}


async def download(bulk, manager) -> Any:
    rows = await bulk.current_rows(manager, "233")
    content = template_workbook(rows=rows, with_ids=True, scope_options=OPTIONS)
    return openpyxl.load_workbook(io.BytesIO(content))


def cell(book: Any, sku: str, header: str) -> Any:
    sheet = book["Apoyos"]
    headers = [item.value for item in sheet[1]]
    for row in range(2, sheet.max_row + 1):
        if sheet.cell(row=row, column=headers.index("SKU JDH") + 1).value == sku:
            return sheet.cell(row=row, column=headers.index(header) + 1)
    raise AssertionError(sku)


async def upload(bulk, manager, book: Any, **options: Any):
    buffer = io.BytesIO()
    book.save(buffer)
    return await bulk.load(
        manager, "apoyos.xlsx", buffer.getvalue(), supplier_code="233", **options
    )


async def test_a_download_uploaded_as_it_came_changes_nothing(bulk, manager, stored) -> None:
    book = await download(bulk, manager)

    headers = [item.value for item in book["Apoyos"][1]]
    assert headers[-1] == "ID apoyo" and "Validación" not in headers
    assert "Bodega promocional" in headers
    assert cell(book, "1128", "ID apoyo").value == str(stored["1128"].id)
    # A percentage reads as one, and an exception shows its margin.
    value = cell(book, "1128", "Valor apoyo")
    assert (value.value, value.number_format) == (0.05, "0.00%")
    assert cell(book, "3474", "Excepción margen mínimo autorizado JDH").value == 0.06
    report = await upload(bulk, manager, book)
    assert report.errors == []
    assert (report.unchanged, report.to_create, report.to_update, report.to_retire) == (3, 0, 0, 0)


async def test_a_new_value_or_end_updates_the_same_support(bulk, repo, manager, stored) -> None:
    book = await download(bulk, manager)
    cell(book, "1128", "Valor apoyo").value = 0.07
    cell(book, "8749", "Fecha Fin").value = date(2026, 11, 30)

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == []
    assert (report.to_update, report.unchanged, report.to_create) == (2, 1, 0)
    assert repo.items[stored["1128"].id].data.supplier_value == Decimal("0.07")
    assert repo.items[stored["8749"].id].data.valid_to == date(2026, 11, 30)


async def test_an_emptied_cell_clears_the_field(bulk, repo, manager, stored) -> None:
    # The download shows everything the support holds: an empty end is «sin fecha final».
    book = await download(bulk, manager)
    cell(book, "1128", "Fecha Fin").value = None
    cell(book, "8749", "Excepción margen mínimo autorizado JDH").value = None

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == [] and report.to_update == 2
    assert repo.items[stored["1128"].id].data.valid_to is None
    assert repo.items[stored["8749"].id].data.supported_margin_pct is None


async def test_a_later_start_renews_the_support_and_expires_the_previous_one(
    bulk, repo, manager, stored
) -> None:
    old = stored["8749"]
    repo.items[old.id] = replace(old, data=replace(old.data, group_wide=True))
    book = await download(bulk, manager)
    cell(book, "8749", "Fecha Inicio").value = date(2026, 11, 1)
    cell(book, "8749", "Valor apoyo").value = 2800

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == []
    assert (report.to_create, report.to_retire, report.unchanged) == (1, 1, 2)
    previous = repo.items[old.id].data
    assert (previous.valid_to, previous.supplier_value) == (date(2026, 10, 31), Decimal("3000"))
    renewed = repo.items[report.created[0]].data
    assert (renewed.valid_from, renewed.valid_to) == (date(2026, 11, 1), None)
    assert renewed.supplier_value == Decimal("2800") and renewed.value_unit == "caja"
    # A group's support stays the whole group's.
    assert renewed.group_wide
    # The same file again finds the renewal: nothing is created twice.
    again = await upload(bulk, manager, book)
    assert again.errors == [] and (again.to_create, again.to_retire) == (0, 0)


async def test_a_renewal_after_the_end_leaves_the_previous_one_as_it_was(
    bulk, repo, manager, stored
) -> None:
    book = await download(bulk, manager)
    cell(book, "1128", "Fecha Inicio").value = date(2027, 1, 1)
    cell(book, "1128", "Fecha Fin").value = date(2027, 6, 30)

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == [] and (report.to_create, report.to_retire) == (1, 0)
    assert repo.items[stored["1128"].id].data.valid_to == date(2026, 12, 31)


async def test_an_earlier_start_corrects_the_same_support(bulk, repo, manager, stored) -> None:
    book = await download(bulk, manager)
    cell(book, "1128", "Fecha Inicio").value = date(2026, 6, 1)

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == [] and (report.to_update, report.to_create) == (1, 0)
    assert repo.items[stored["1128"].id].data.valid_from == date(2026, 6, 1)


async def test_a_support_that_has_not_started_is_moved_not_renewed(
    bulk, repo, manager, stored
) -> None:
    # Expiring it the day before the new start would put it in force until then.
    item = stored["1128"]
    repo.items[item.id] = replace(item, data=replace(item.data, valid_from=date(2026, 11, 1)))
    book = await download(bulk, manager)
    cell(book, "1128", "Fecha Inicio").value = date(2026, 12, 1)

    report = await upload(bulk, manager, book, apply=True)

    assert report.errors == [] and (report.to_update, report.to_create) == (1, 0)
    assert repo.items[item.id].data.valid_from == date(2026, 12, 1)


async def test_a_row_without_an_id_is_a_new_support(bulk, manager, stored) -> None:
    book = await download(bulk, manager)
    sheet = book["Apoyos"]
    headers = [item.value for item in sheet[1]]
    values = {
        "Clase apoyo": "Apoyo táctico",
        "Tipo apoyo": "% Apoyo en Costo",
        "Valor apoyo": 0.04,
        "Unidad valor": "Unidad",
        "Fecha Inicio": date(2026, 10, 1),
        "NIT Cliente": "830012863",
        "SKU JDH": "1128",
    }
    for header, value in values.items():
        sheet.cell(row=5, column=headers.index(header) + 1, value=value)

    report = await upload(bulk, manager, book)

    assert report.errors == [] and (report.to_create, report.unchanged) == (1, 3)


@pytest.mark.parametrize(
    ("start", "message"),
    [
        # The same key as the row it was typed from: the same support, twice in the file.
        (date(2026, 7, 1), "Fila repetida"),
        # Another start inside its dates: a double support of the same customer and reference.
        (date(2026, 9, 1), "Se cruza con la fila 2"),
    ],
)
async def test_a_row_without_an_id_that_repeats_a_support_of_the_file_is_an_error(
    bulk, manager, stored, start, message
) -> None:
    book = await download(bulk, manager)
    sheet = book["Apoyos"]
    headers = [item.value for item in sheet[1]]
    for column, item in enumerate(list(sheet[2]), start=1):
        sheet.cell(row=5, column=column, value=item.value)
    sheet.cell(row=5, column=headers.index("ID apoyo") + 1).value = None
    sheet.cell(row=5, column=headers.index("Fecha Inicio") + 1).value = start

    report = await upload(bulk, manager, book, apply=True)

    assert report.blocked and not report.applied
    assert [issue.row_number for issue in report.errors] == [5]
    assert message in report.errors[0].message


@pytest.mark.parametrize(
    ("header", "value", "message"),
    [
        ("NIT Cliente", "830012863", "es de otro cliente"),
        ("SKU JDH", "1001", "es de otra referencia"),
        ("ID apoyo", "no-es-un-id", "no es un ID"),
        ("ID apoyo", str(uuid4()), "no existe"),
    ],
)
async def test_an_id_belongs_to_one_customer_and_reference(
    bulk, manager, stored, header, value, message
) -> None:
    book = await download(bulk, manager)
    cell(book, "1128", header).value = value

    report = await upload(bulk, manager, book, apply=True)

    assert report.blocked and not report.applied
    assert [issue.row_number for issue in report.errors] == [2]
    assert message in report.errors[0].message


async def test_a_copied_row_with_its_id_is_an_error(bulk, manager, stored) -> None:
    book = await download(bulk, manager)
    sheet = book["Apoyos"]
    for column, item in enumerate(list(sheet[2]), start=1):
        sheet.cell(row=5, column=column, value=item.value)
    headers = [item.value for item in sheet[1]]
    sheet.cell(row=5, column=headers.index("Fecha Inicio") + 1, value=date(2026, 12, 1))

    report = await upload(bulk, manager, book)

    assert report.blocked and "está en la fila 2" in report.errors[0].message


async def test_a_support_in_review_stays_in_review(bulk, repo, manager, stored) -> None:
    item = stored["1128"]
    repo.items[item.id] = replace(item, data=replace(item.data, status="pendiente_revision"))
    book = await download(bulk, manager)

    assert (await upload(bulk, manager, book)).unchanged == 3


async def test_only_managers_download_the_supports(bulk) -> None:
    with pytest.raises(ForbiddenError):
        await bulk.current_rows(person("asesor@jdh.com.co"), "233")


# ------------------------------------------------------------------ the scope lists


def test_the_scope_columns_are_lists_and_say_co() -> None:
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(scope_options=OPTIONS)))
    sheet, values = book["Apoyos"], book["Valores"]
    headers = [item.value for item in sheet[1]]
    assert "C.O." in headers and "Regional" not in headers
    assert "Margen mínimo camarón" in headers
    checks = {
        str(item.sqref).split("2:")[0]: item for item in sheet.data_validations.dataValidation
    }
    titles = [item.value for item in values[1]]
    for header, name in (
        ("C.O.", "regionals"),
        ("Unidad Negocio", "business_units"),
        ("Canal", "channels"),
    ):
        letter = sheet.cell(row=1, column=headers.index(header) + 1).column_letter
        # A warning, not a stop: several values go separated by commas.
        assert (checks[letter].type, checks[letter].errorStyle) == ("list", "warning")
        column = titles.index(header) + 1
        listed = [values.cell(row=row, column=column).value for row in range(2, 20)]
        assert [item for item in listed if item] == OPTIONS[name]


@pytest.mark.parametrize(
    ("header", "value", "field", "expected"),
    [
        ("C.O.", "Antioquia", "regionals", ("ANTIOQUIA",)),
        ("Regional", "Centro / Costa", "regionals", ("CENTRO", "COSTA")),
        ("Canal", BAKERIES, "channels", (BAKERIES,)),
        ("Canal", f"{BAKERIES}; Restaurantes", "channels", (BAKERIES, "RESTAURANTES")),
        ("Canal", "Vending machine de cafe", "channels", ("VENDING MACHINE DE CAFÉ",)),
        ("Canal", "Restaurante", "channels", ("RESTAURANTE",)),
        ("Unidad Negocio", "Aco Uraba", "business_units", ("ACO URABA",)),
        ("Unidad Negocio", "Food", "business_units", ("FOOD SERVICE",)),
    ],
)
async def test_a_scope_value_of_the_list_is_read_whole(
    bulk, repo, manager, service_with_lists, header, value, field, expected
) -> None:
    content = HEADER.replace("\n", f",{header}\n") + ROWS.split("\n")[0] + f',"{value}"\n'

    report = await bulk.load(
        manager, "a.csv", content.encode("utf-8"), supplier_code="233", apply=True
    )

    assert report.errors == []
    (saved,) = repo.items.values()
    assert getattr(saved.data, field) == expected


async def test_an_unknown_scope_value_is_an_error(bulk, manager, service_with_lists) -> None:
    # It used to load and cover nobody.
    content = HEADER.replace("\n", ",C.O.\n") + ROWS.split("\n")[0] + ",Antiokia\n"

    report = await bulk.load(manager, "a.csv", content.encode("utf-8"), supplier_code="233")

    assert report.blocked and report.errors[0].field == "regionals"
    assert "«ANTIOKIA» no está en el maestro de clientes" in report.errors[0].message
