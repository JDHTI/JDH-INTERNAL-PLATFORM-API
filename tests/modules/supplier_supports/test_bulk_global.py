"""A bulk file with rows that create a global support (no NIT or no SKU, 2026-12-18): the
simulation lists them and the file only loads once they are confirmed."""

from __future__ import annotations

HEADER = (
    "Clase apoyo,Tipo apoyo,Valor apoyo,Unidad valor,Fecha Inicio,Fecha Fin,NIT,SKU JDH,Regional\n"
)
ROW = "Apoyo táctico,% Apoyo en Costo,5%,Unidad,01/07/2026,31/12/2026,800116299,1128,\n"
# The 10360 case: a regional's row whose NIT was left empty.
NO_NIT = "Apoyo táctico,% Apoyo en Costo,5%,Unidad,01/07/2026,31/12/2026,,8749,Antioquia\n"


async def load(bulk, manager, content: str, **kwargs):
    return await bulk.load(
        manager, "apoyos.csv", content.encode("utf-8"), supplier_code="233", **kwargs
    )


async def test_the_simulation_lists_the_rows_that_create_a_global_support(bulk, manager) -> None:
    report = await load(bulk, manager, HEADER + ROW + NO_NIT)

    assert not report.blocked and report.to_create == 2
    assert report.global_rows == 1 and report.global_confirmation_required
    [row] = report.global_preview
    assert row.position == 3
    assert row.customer_scope == "regional" and row.customer_scope_label == "Regional ANTIOQUIA"
    assert row.product_scope_label == "Ref. 8749"
    assert "todos los clientes de Regional ANTIOQUIA" in (row.warning or "")


async def test_an_unconfirmed_file_with_global_rows_is_not_written(bulk, repo, manager) -> None:
    report = await load(bulk, manager, HEADER + ROW + NO_NIT, apply=True)

    assert not report.applied and report.global_confirmation_required
    assert repo.items == {}


async def test_a_confirmed_file_loads_its_global_rows(bulk, repo, manager) -> None:
    report = await load(bulk, manager, HEADER + ROW + NO_NIT, apply=True, confirm_global=True)

    assert report.applied and len(report.created) == 2
    assert report.global_rows == 1 and not report.global_confirmation_required
    assert sorted(item.data.customer_nit or "" for item in repo.items.values()) == [
        "",
        "800116299",
    ]


async def test_a_file_without_global_rows_needs_no_confirmation(bulk, repo, manager) -> None:
    report = await load(bulk, manager, HEADER + ROW, apply=True)

    assert report.applied and report.global_rows == 0
    assert not report.global_confirmation_required and len(repo.items) == 1
