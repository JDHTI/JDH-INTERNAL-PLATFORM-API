"""Rules v2 in the bulk load: crossings, the «Validación» column and the business-group upload."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import date
from decimal import Decimal

import openpyxl
import pytest

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.supplier_supports.infrastructure.bulk_file import template_workbook
from tests.modules.supplier_supports.conftest import person

HEADER = "Clase apoyo,Tipo apoyo,Valor apoyo,Unidad valor,Fecha Inicio,Fecha Fin,NIT,SKU JDH\n"
ROW = "Apoyo táctico,% Apoyo en Costo,5%,Unidad,01/07/2026,31/12/2026,800116299,1128\n"


async def load(bulk, manager, content: str, **kwargs):
    return await bulk.load(
        manager, "apoyos.csv", content.encode("utf-8"), supplier_code="233", **kwargs
    )


async def test_kind_and_type_labels_are_read(bulk, repo, manager) -> None:
    report = await load(bulk, manager, HEADER + ROW, apply=True)

    assert report.errors == [] and report.to_create == 1
    saved = next(iter(repo.items.values()))
    assert (saved.data.kind, saved.data.calc_method) == ("tactico_cliente", "pct_costo")


async def test_a_row_that_creates_a_support_must_say_its_value_unit(bulk, repo, manager) -> None:
    # BI, 2026-11-20: «Unidad valor» is required to create a support, but not in a margin
    # exception (it carries no money) nor in a row that updates a stored support.
    report = await load(bulk, manager, HEADER + ROW.replace(",Unidad,", ",,"), apply=True)

    assert report.blocked and not report.applied and repo.items == {}
    assert [(issue.row_number, issue.field) for issue in report.errors] == [(2, "value_unit")]
    assert "obligatoria" in report.errors[0].message

    header = HEADER.replace("\n", ",Excepción margen mínimo autorizado JDH\n")
    exception = "Excepción margen JDH,Margen mínimo autorizado,,,01/07/2026,,800116299,8749,6%\n"
    accepted = await load(bulk, manager, header + exception, apply=True)

    assert accepted.errors == [] and accepted.applied and accepted.to_create == 1
    (saved,) = repo.items.values()
    assert (saved.data.kind, saved.data.calc_method) == ("excepcion_margen", "margen_minimo")

    await load(bulk, manager, HEADER + ROW.replace(",Unidad,", ",Caja,"), apply=True)
    stored = next(item for item in repo.items.values() if item.data.product_sku == "1128")
    blank = ROW.replace(",Unidad,", ",,").replace("5%", "6%")

    updated = await load(bulk, manager, HEADER + blank, apply=True)

    assert updated.errors == [] and (updated.to_create, updated.to_update) == (0, 1)
    assert repo.items[stored.id].data.supplier_value == Decimal("0.06")
    assert repo.items[stored.id].data.value_unit == "caja"


PRICE_HEADER = HEADER.replace("\n", ",Precio mínimo autorizado JDH\n")
PRICE_ROW = (
    "Excepción margen JDH,Precio mínimo autorizado,,Unidad,01/07/2026,,800116299,8749,3400\n"
)


async def test_the_authorized_price_column_is_the_price_of_a_precio_minimo(
    bulk, repo, manager
) -> None:
    # 2026-12-17: the bulk template carries the «Precio mínimo autorizado» with its own column.
    box = PRICE_ROW.replace(",Unidad,", ",Caja,").replace(",800116299,", ",,")
    report = await load(bulk, manager, PRICE_HEADER + PRICE_ROW + box.replace("3400", "40800"))

    assert report.errors == [] and report.to_create == 2

    applied = await load(bulk, manager, PRICE_HEADER + PRICE_ROW, apply=True)

    assert applied.errors == [] and applied.applied
    (saved,) = repo.items.values()
    assert (saved.data.kind, saved.data.calc_method) == ("excepcion_margen", "precio_minimo")
    assert (saved.data.supplier_value, saved.data.value_unit) == (Decimal("3400"), "unidad")
    assert (saved.data.product_sku, saved.data.customer_nit) == ("8749", "800116299")


async def test_a_file_with_the_price_in_valor_apoyo_is_still_read(bulk, repo, manager) -> None:
    same = PRICE_ROW.replace(",,Unidad,", ",3400,Unidad,")
    old = "Excepción margen JDH,Precio mínimo autorizado,3400,Unidad,01/07/2026,,800116299,8749\n"

    assert (await load(bulk, manager, PRICE_HEADER + same)).errors == []
    report = await load(bulk, manager, HEADER + old, apply=True)

    assert report.errors == [] and report.applied
    (saved,) = repo.items.values()
    assert saved.data.supplier_value == Decimal("3400")


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (
            ROW.replace("\n", ",3400\n"),
            "Precio mínimo autorizado JDH: solo va con Tipo apoyo Precio mínimo autorizado",
        ),
        (PRICE_ROW.replace(",,Unidad,", ",3500,Unidad,"), "otro valor en Valor apoyo"),
        (PRICE_ROW.replace(",3400\n", ",\n"), "El precio mínimo autorizado necesita el precio"),
        (PRICE_ROW.replace(",8749,", ",,"), "es para una referencia"),
        (PRICE_ROW.replace(",3400\n", ",-5\n"), "mayor que cero"),
    ],
)
async def test_a_wrong_authorized_price_row_is_an_error(bulk, manager, row, message) -> None:
    report = await load(bulk, manager, PRICE_HEADER + row)

    assert report.blocked
    assert message in report.errors[0].message


async def test_a_price_row_with_a_jdh_margin_is_an_error(bulk, repo, manager) -> None:
    # Price or margin, never both (2026-12-17).
    header = PRICE_HEADER.replace("\n", ",Excepción margen mínimo autorizado JDH\n")

    report = await load(bulk, manager, header + PRICE_ROW.replace("\n", ",8%\n"), apply=True)

    assert report.blocked and not report.applied and repo.items == {}
    assert "no lleva margen mínimo JDH" in report.errors[0].message


async def test_a_row_that_crosses_a_stored_support_blocks_or_expires_it(
    bulk, repo, manager
) -> None:
    await load(bulk, manager, HEADER + ROW, apply=True)
    first = next(iter(repo.items.values()))
    crossing = HEADER + ROW.replace("01/07/2026", "01/10/2026").replace("31/12/2026", "")

    blocked = await load(bulk, manager, crossing, apply=True)
    assert blocked.blocked and "Se cruza con un apoyo vigente" in blocked.errors[0].message

    report = await load(bulk, manager, crossing, apply=True, on_overlap="vencer_anterior")
    assert report.applied and report.to_retire == 1 and report.retired == [first.id]
    assert repo.items[first.id].data.valid_to == date(2026, 9, 30)


async def test_two_rows_of_the_file_that_cross_are_an_error(bulk, manager) -> None:
    other = ROW.replace("01/07/2026", "01/12/2026").replace("31/12/2026", "")

    report = await load(bulk, manager, HEADER + ROW + other)

    assert report.blocked and "Se cruza con la fila 2" in report.errors[0].message


async def test_validation_no_expires_blank_skips_and_si_updates(bulk, repo, manager) -> None:
    rows = ROW + ROW.replace("1128", "8749") + ROW.replace("1128", "3474")
    await load(bulk, manager, HEADER + rows, apply=True)
    by_sku = {item.data.product_sku: item.id for item in repo.items.values()}
    header = HEADER.replace("\n", ",Validación,Observaciones\n")
    validated = (
        ROW.replace("\n", ",No,El proveedor ya no lo apoya\n")
        + ROW.replace("1128", "8749").replace("5%", "6%").replace("\n", ",Sí,\n")
        + ROW.replace("1128", "3474").replace("\n", ",,\n")
    )

    report = await load(bulk, manager, header + validated, apply=True)

    assert report.errors == [] and report.skipped == 1
    assert (report.to_retire, report.to_update) == (1, 1)
    expired = repo.items[by_sku["1128"]].data
    assert expired.valid_to == date(2026, 10, 8)  # yesterday
    assert repo.items[by_sku["8749"]].data.supplier_value == Decimal("0.06")
    bad = await load(bulk, manager, header + ROW.replace("\n", ",Tal vez,\n"))
    assert bad.blocked and "escribe Sí o No" in bad.errors[0].message


def test_the_short_template_has_bi_order_dropdowns_and_date_checks() -> None:
    book = openpyxl.load_workbook(io.BytesIO(template_workbook()))
    sheet = book["Apoyos"]

    headers = [cell.value for cell in sheet[1]]
    assert headers == [
        "Clase apoyo",
        "Tipo apoyo",
        "Valor apoyo",
        "Unidad valor",
        "Excepción margen mínimo autorizado JDH",
        # The price of a «Precio mínimo autorizado» has its own column (2026-12-17).
        "Precio mínimo autorizado JDH",
        # The guaranteed margin is the «Valor apoyo» since 2026-12-10.
        "Margen mínimo camarón",
        "Fecha Inicio",
        "Fecha Fin",
        "NIT Cliente",
        "Cliente",
        "Sucursal",
        "Grupo Empresarial",
        "SKU JDH",
        "SKU Proveedor",
        "C.O.",
        "Unidad Negocio",
        "Canal",
        "Bodega",
    ]
    checks = {str(item.sqref).split(":")[0]: item for item in sheet.data_validations.dataValidation}
    assert checks["A2"].type == "list" and checks["B2"].type == "list"
    assert checks["D2"].type == "list" and checks["H2"].type == "date"
    # The date columns are dates down to Excel's last row (it used to stop at row 2001), so
    # what is typed in any row is a date.
    assert str(checks["H2"].sqref) == "H2:H1048576"
    assert {sheet.column_dimensions[column].number_format for column in "HI"} == {"dd/mm/yyyy"}
    assert sheet.column_dimensions["J"].number_format == "General"
    # The margins are percentages on the whole column, with a decimal check (2026-12-07): the
    # supplier's minimum may be negative, the exception's from 0. The guaranteed margin is the
    # «Valor apoyo» since 2026-12-10.
    assert {sheet.column_dimensions[column].number_format for column in "EG"} == {"0.00%"}
    margins = {column: checks[f"{column}2"] for column in "EG"}
    assert {item.type for item in margins.values()} == {"decimal"}
    assert str(margins["G"].sqref) == "G2:G1048576"
    assert [(item.formula1, item.formula2) for item in margins.values()] == [
        ("0", "0.9999"),
        ("-0.9999", "0.9999"),
    ]
    # The authorized price is pesos above zero, not a percentage.
    assert (checks["F2"].type, checks["F2"].operator, checks["F2"].formula1) == (
        "decimal",
        "greaterThan",
        "0",
    )
    assert sheet.column_dimensions["F"].number_format == "General"
    comments = {cell.value: cell.comment.text for cell in sheet[1] if cell.comment}
    minimum = comments["Margen mínimo camarón"]
    assert "-5 = -5 %" in minimum and "Vacío = el Mínimo apoyado por proveedor" in minimum
    assert comments["Precio mínimo autorizado JDH"] == (
        "Obligatorio: Con Tipo apoyo Precio mínimo autorizado."
    )
    # Orange: required by type.
    assert {sheet[f"{column}1"].fill.start_color.rgb[-6:] for column in "EF"} == {"B45309"}
    # The supplier's minimum is optional since 2026-12-10: blue.
    assert sheet["G1"].fill.start_color.rgb[-6:] == "1F3A5F"
    assert "Apoyo táctico" in [cell.value for cell in book["Valores"]["A"]]
    grouped = openpyxl.load_workbook(io.BytesIO(template_workbook(groups=True)))["Apoyos"]
    group_headers = [cell.value for cell in grouped[1]]
    assert "Grupo Empresarial" in group_headers and "NIT Cliente" not in group_headers


async def test_the_download_with_data_goes_back_with_its_validation(bulk, repo, manager) -> None:
    await load(bulk, manager, HEADER + ROW + ROW.replace("1128", "8749"), apply=True)
    rows = await bulk.export_rows(manager, "233")
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(rows=rows, validation=True)))
    sheet = book["Apoyos"]
    headers = [cell.value for cell in sheet[1]]
    assert headers[-2:] == ["Observaciones", "Validación"]
    assert [row[0] for row in sheet.iter_rows(min_row=2, values_only=True) if row[0]] == [
        "Apoyo táctico",
        "Apoyo táctico",
    ]
    start = sheet.cell(row=2, column=headers.index("Fecha Inicio") + 1)
    assert start.value.date() == date(2026, 7, 1) and start.number_format == "dd/mm/yyyy"
    column = headers.index("Validación") + 1
    sheet.cell(row=2, column=column, value="No")
    sheet.cell(row=2, column=headers.index("Observaciones") + 1, value="Sin apoyo 2027")
    sheet.cell(row=3, column=column, value="Sí")
    buffer = io.BytesIO()
    book.save(buffer)

    report = await bulk.load(
        manager, "validado.xlsx", buffer.getvalue(), supplier_code="233", apply=True
    )

    assert report.errors == [] and report.to_retire == 1 and report.unchanged == 1
    expired = next(item for item in repo.items.values() if item.data.product_sku == "1128")
    assert expired.data.valid_to == date(2026, 10, 8)
    with pytest.raises(InvalidInputError, match="desconocido"):
        await bulk.export_rows(manager, "000")


async def test_the_download_with_data_writes_the_authorized_price_in_its_column(
    bulk, manager
) -> None:
    await load(bulk, manager, PRICE_HEADER + PRICE_ROW, apply=True)
    rows = await bulk.export_rows(manager, "233")
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(rows=rows, validation=True)))
    sheet = book["Apoyos"]
    headers = [cell.value for cell in sheet[1]]
    (row,) = [row for row in sheet.iter_rows(min_row=2, values_only=True) if row[0]]

    assert row[headers.index("Precio mínimo autorizado JDH")] == 3400
    assert row[headers.index("Valor apoyo")] is None
    sheet.cell(row=2, column=headers.index("Validación") + 1, value="Sí")
    buffer = io.BytesIO()
    book.save(buffer)

    report = await bulk.load(manager, "validado.xlsx", buffer.getvalue(), supplier_code="233")

    assert report.errors == [] and report.unchanged == 1


async def test_rows_already_ended_are_counted_and_still_load(bulk, repo, manager) -> None:
    # 2026-12-18: a support that ended is valid to keep for the record; the report says how
    # many rows are so, for the UI to ask before applying.
    ended = ROW.replace("1128", "8749").replace("31/12/2026", "30/09/2026")

    report = await load(bulk, manager, HEADER + ROW + ended)

    assert report.errors == [] and report.expired_rows == 1
    assert report.expired_row_numbers == [3]
    applied = await load(bulk, manager, HEADER + ROW + ended, apply=True)
    assert applied.applied and len(repo.items) == 2
    again = await load(bulk, manager, HEADER + ROW + ended)
    assert again.unchanged == 2 and again.expired_rows == 0


async def test_the_download_of_a_search_goes_back_through_the_load(bulk, repo, manager) -> None:
    # 2026-12-18: what the master's filters show, in the full template, to fix and upload.
    await load(bulk, manager, HEADER + ROW + ROW.replace("1128", "8749"), apply=True)

    rows = await bulk.export_filtered(manager, {"q": "1128", "page": 3, "size": 10})

    # The search gets the table's filters, from its first page (the fake ignores them).
    assert repo.last_search.q == "1128"
    assert (repo.last_search.page, repo.last_search.size) == (1, 200)
    assert [row["product_sku"] for row in rows] == ["1128", "8749"]
    assert rows[0]["supplier_code"] == "233"
    book = openpyxl.load_workbook(io.BytesIO(template_workbook(None, True, rows=rows)))
    sheet = book["Apoyos"]
    headers = [cell.value for cell in sheet[1]]
    assert "Validación" not in headers
    sheet.cell(row=2, column=headers.index("Fecha Fin") + 1, value=date(2026, 11, 30))
    buffer = io.BytesIO()
    book.save(buffer)

    report = await bulk.load(manager, "corregido.xlsx", buffer.getvalue(), apply=True)

    assert report.errors == [] and (report.to_update, report.unchanged) == (1, 1)
    assert report.to_create == 0
    fixed = next(item for item in repo.items.values() if item.data.product_sku == "1128")
    assert fixed.data.valid_to == date(2026, 11, 30)


async def test_only_managers_download_a_search(bulk) -> None:
    with pytest.raises(ForbiddenError):
        await bulk.export_filtered(person("asesor@jdh.com.co"), {})


async def test_the_key_is_supplier_nit_sku_and_start(bulk, repo, manager) -> None:
    await load(bulk, manager, HEADER + ROW, apply=True)
    # Another class, same supplier, NIT, SKU and start: the same support, updated.
    header = HEADER.replace("\n", ",Referencia externa\n")
    other = ROW.replace("Apoyo táctico", "Actividad descuento temporal").replace("\n", ",AC-9\n")

    report = await load(bulk, manager, header + other, apply=True)

    assert report.errors == [] and (report.to_create, report.to_update) == (0, 1)
    (saved,) = repo.items.values()
    assert (saved.data.kind, saved.data.external_ref) == ("actividad_temporal", "AC-9")


async def test_the_supplier_sku_comes_from_the_product_master(bulk, repo, lookup, manager) -> None:
    lookup.products["1128"] = replace(lookup.products["1128"], supplier_sku="FAM-77")
    header = HEADER.replace("\n", ",SKU Proveedor\n")

    report = await load(bulk, manager, header + ROW.replace("\n", ",OTRO\n"), apply=True)

    assert report.errors == [] and report.to_create == 1
    (saved,) = repo.items.values()
    assert (saved.data.product_sku, saved.data.supplier_sku) == ("1128", "FAM-77")


async def test_a_business_group_row_becomes_one_support_per_customer(bulk, repo, manager) -> None:
    header = (
        "Clase apoyo,Tipo apoyo,Valor apoyo,Unidad valor,Fecha Inicio,Fecha Fin,"
        "Grupo Empresarial,SKU JDH\n"
    )
    row = "Apoyo táctico,% Apoyo en Costo,5%,Unidad,01/07/2026,31/12/2026,Grupo Goddard,1128\n"

    report = await load(bulk, manager, header + row, apply=True, groups=True)

    assert report.errors == [] and report.group_supports == 2 and report.to_create == 2
    customers = {item.data.customer_nit for item in repo.items.values()}
    assert customers == {"900430148", "830012863"}
    assert {item.data.customer_group for item in repo.items.values()} == {"Grupo Goddard"}
    # Each copy covers the whole group (also a customer that joins it later).
    assert all(item.data.group_wide for item in repo.items.values())
    # A copy loaded before the flag existed is marked when the group is uploaded again.
    first = next(iter(repo.items.values()))
    repo.items[first.id] = replace(first, data=replace(first.data, group_wide=False))
    again = await load(bulk, manager, header + row, apply=True, groups=True)
    assert again.to_update == 1 and repo.items[first.id].data.group_wide
    unknown = await load(bulk, manager, header + row.replace("Goddard", "Nadie"), groups=True)
    assert unknown.blocked and "no tiene clientes activos" in unknown.errors[0].message
    with pytest.raises(InvalidInputError, match="columna Grupo"):
        await load(bulk, manager, HEADER + ROW, groups=True)


@pytest.mark.parametrize("label", ["Excepción JDH", "Excepción margen JDH"])
async def test_the_jdh_exception_is_read_by_its_name_and_the_old_one(
    bulk, repo, manager, label
) -> None:
    row = PRICE_ROW.replace("Excepción margen JDH", label)

    report = await load(bulk, manager, PRICE_HEADER + row, apply=True)

    assert report.errors == []
    (saved,) = repo.items.values()
    assert saved.data.kind == "excepcion_margen"
    values = openpyxl.load_workbook(io.BytesIO(template_workbook()))["Valores"]
    kinds = [cell.value for cell in values["A"]]
    assert "Excepción JDH" in kinds and "Excepción margen JDH" not in kinds
