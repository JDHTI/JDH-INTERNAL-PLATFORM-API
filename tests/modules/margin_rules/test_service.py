"""Ajuste de márgenes: supplier margins, exceptions, recompute and access."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.margin_rules.domain.entities import ExceptionInput
from tests.modules.margin_rules.conftest import MARGIN_MANAGER, MARGIN_READER
from tests.modules.supplier_supports.conftest import person

D = Decimal
FAMILIA = {"food": "0.18", "mayoristas": "13", "masivo_food": "0.15", "market": "18 %"}
BRINSA = {"food": "0.20", "mayoristas": "0.13", "masivo_food": "0.20", "market": "0.18"}


def margins_of(repository, sku):
    return next(item for item in repository.products if item.key.sku == sku)


async def test_setting_a_supplier_recomputes_its_products(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)

    supplier, report = await margin_service.set_supplier(manager, "233", FAMILIA, "Maestro 2026")

    assert supplier.mayoristas == D("0.13") and supplier.market == D("0.18")
    assert supplier.supplier_name == "FAMILIA SANCELA"
    assert report.changed == 2
    product = margins_of(margin_repository, "1")
    assert product.values["margin_list"] == D("0.18")
    assert product.rules["margin_list"] == "proveedor"
    # Brinsa (70) and KIVE (1259) are not configured: 2 active products without a supplier.
    assert report.without_supplier == 2
    (change, recompute) = margin_repository.history[-2:]
    assert change.entity == "proveedor" and change.ref == "233" and change.actor == MARGIN_MANAGER
    assert recompute.entity == "recalculo"


async def test_recompute_writes_only_changed(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)

    report = await margin_service.recompute("sync")

    assert report.changed == 0
    assert report.products == len(margin_repository.products)


async def test_recompute_includes_inactive(margin_service, margin_repository):
    await margin_service.set_supplier(person(MARGIN_MANAGER), "70", BRINSA, None)

    inactive = margins_of(margin_repository, "4")
    assert inactive.values["margin_list"] == D("0.20")


async def test_unknown_supplier_rejected(margin_service):
    with pytest.raises(NotFoundError, match="999"):
        await margin_service.set_supplier(person(MARGIN_MANAGER), "999", FAMILIA, None)


async def test_bad_margin_rejected(margin_service):
    with pytest.raises(InvalidInputError, match="Mayoristas"):
        await margin_service.set_supplier(
            person(MARGIN_MANAGER), "233", {**FAMILIA, "mayoristas": "abc"}, None
        )


async def test_exception_needs_manage(margin_service):
    data = ExceptionInput(None, "grupo", "DISPENSADORES", None, "0.10", None)
    with pytest.raises(ForbiddenError):
        await margin_service.create_exception(person(MARGIN_READER), data)
    with pytest.raises(ForbiddenError):
        await margin_service.set_supplier(person(MARGIN_READER), "233", FAMILIA, None)
    with pytest.raises(ForbiddenError):
        await margin_service.overview(person("otro@jdh.com.co"))


async def test_create_exception_recomputes_and_logs(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)

    created, report = await margin_service.create_exception(
        manager, ExceptionInput("233", "grupo", "Dispensadores", None, "10", "Observación")
    )

    assert created.margin == D("0.10") and created.value == "Dispensadores"
    assert report.changed == 1
    product = margins_of(margin_repository, "1")
    assert product.values["margin_list"] == D("0.10")
    assert product.values["margin_market"] == D("0.18")
    assert product.rules["margin_wholesale"] == f"excepcion:{created.id}"
    assert any(item.entity == "excepcion" for item in margin_repository.history)


async def test_sku_exception_requires_supplier_and_own_product(margin_service):
    manager = person(MARGIN_MANAGER)
    with pytest.raises(InvalidInputError, match="proveedor"):
        await margin_service.create_exception(
            manager, ExceptionInput(None, "sku", "1", None, "0.10", None)
        )
    with pytest.raises(InvalidInputError, match="La referencia 3 no es del proveedor 233"):
        await margin_service.create_exception(
            manager, ExceptionInput("233", "sku", "3", None, "0.10", None)
        )


async def test_unknown_category_rejected(margin_service):
    manager = person(MARGIN_MANAGER)
    with pytest.raises(InvalidInputError, match="No hay productos con la categoría «JUGUETES»"):
        await margin_service.create_exception(
            manager, ExceptionInput(None, "categoria", "JUGUETES", None, "0.10", None)
        )
    with pytest.raises(InvalidInputError, match="del proveedor 233"):
        await margin_service.create_exception(
            manager, ExceptionInput("233", "categoria", "ALIMENTOS", None, "0.10", None)
        )


async def test_bad_scope_channel_or_margin_rejected(margin_service):
    manager = person(MARGIN_MANAGER)
    with pytest.raises(InvalidInputError, match="Tipo"):
        await margin_service.create_exception(
            manager, ExceptionInput(None, "marca", "X", None, "0.10", None)
        )
    with pytest.raises(InvalidInputError, match="Canal"):
        await margin_service.create_exception(
            manager, ExceptionInput(None, "categoria", "ASEO", "market", "0.10", None)
        )
    with pytest.raises(InvalidInputError, match="margen"):
        await margin_service.create_exception(
            manager, ExceptionInput(None, "categoria", "ASEO", None, "0", None)
        )


async def test_duplicate_active_exception_rejected(margin_service):
    manager = person(MARGIN_MANAGER)
    data = ExceptionInput(None, "categoria", "ASEO", None, "0.20", None)
    await margin_service.create_exception(manager, data)
    with pytest.raises(ConflictError):
        await margin_service.create_exception(manager, data)


async def test_delete_exception_deactivates_and_restores_supplier_margin(
    margin_service, margin_repository
):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)
    created, _ = await margin_service.create_exception(
        manager, ExceptionInput("233", "grupo", "DISPENSADORES", None, "0.10", None)
    )

    report = await margin_service.delete_exception(manager, created.id)

    assert report.changed == 1
    assert margin_repository.stored_exceptions[created.id].is_active is False
    assert margins_of(margin_repository, "1").values["margin_list"] == D("0.18")


async def test_update_exception_changes_margin(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)
    created, _ = await margin_service.create_exception(
        manager, ExceptionInput("233", "grupo", "DISPENSADORES", None, "0.10", None)
    )

    updated, _ = await margin_service.update_exception(
        manager,
        created.id,
        ExceptionInput("233", "grupo", "DISPENSADORES", "mayoristas", "0.11", None),
    )

    assert updated.channel == "mayoristas" and updated.created_at == created.created_at
    product = margins_of(margin_repository, "1")
    assert product.values["margin_wholesale"] == D("0.11")
    assert product.values["margin_list"] == D("0.18")


async def test_nothing_is_written_until_the_rules_are_live(margin_service, margin_repository):
    """Right after the deploy no supplier has margins: a recompute must not wipe them."""

    margin_repository.live = False
    first = margin_repository.products[0]
    margins_row = replace(first, values={**first.values, "margin_list": D("0.30")})
    margin_repository.products[0] = margins_row
    manager = person(MARGIN_MANAGER)

    _, report = await margin_service.set_supplier(manager, "233", FAMILIA, None)

    # What would change is reported; nothing is written.
    assert report.applied is False and report.changed == 2
    assert margin_repository.writes == []
    assert margins_of(margin_repository, "1") == margins_row
    assert (await margin_service.recompute("sync")).applied is False
    with pytest.raises(ForbiddenError):
        await margin_service.activate(person(MARGIN_READER))

    activated = await margin_service.activate(manager)

    assert activated.applied is True and margin_repository.live is True
    assert margins_of(margin_repository, "1").values["margin_list"] == D("0.18")
    overview = await margin_service.overview(manager)
    assert overview.is_live is True


async def test_a_supplier_with_every_margin_blank_is_removed(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)

    _, report = await margin_service.set_supplier(manager, "233", {}, None)

    assert "233" not in margin_repository.stored_suppliers
    assert margins_of(margin_repository, "1").values["margin_list"] is None
    overview = await margin_service.overview(manager)
    assert "233" in {item.supplier_code for item in overview.unconfigured}
    assert report.without_supplier == 4


async def test_recompute_takes_the_lock_and_logs_only_changes(margin_service, margin_repository):
    manager = person(MARGIN_MANAGER)
    await margin_service.set_supplier(manager, "233", FAMILIA, None)
    logged = len(margin_repository.history)

    await margin_service.recompute("sync")

    assert len(margin_repository.history) == logged
    assert margin_repository.locks == 2


async def test_overview_lists_unconfigured_suppliers(margin_service):
    await margin_service.set_supplier(person(MARGIN_MANAGER), "233", FAMILIA, None)

    overview = await margin_service.overview(person(MARGIN_READER))

    assert overview.can_manage is False
    assert [item.supplier_code for item in overview.suppliers] == ["233"]
    unconfigured = {item.supplier_code: item for item in overview.unconfigured}
    # Brinsa's inactive product does not count.
    assert unconfigured["70"].active_products == 1
    assert unconfigured["1259"].supplier_name == "KIVE ANDINA"


async def many(service, skus, **values):
    base = {"supplier_code": "233", "channel": "food", "margin": "12", "note": None}
    return await service.save_sku_exceptions(
        person(MARGIN_MANAGER), skus=skus, **{**base, **values}
    )


async def test_one_condition_for_many_references_saves_an_exception_each(
    margin_service, margin_repository
):
    # 2026-12-22: pasted from Excel, with repeats, blanks and numbers as 2.0.
    await margin_service.set_supplier(person(MARGIN_MANAGER), "233", FAMILIA, None)
    locks = margin_repository.locks

    preview = await many(margin_service, ["1", " 2.0 ", "1", "", "3", "999"])

    assert not preview.applied and margin_repository.stored_exceptions == {}
    assert [(item.sku, item.action) for item in preview.items] == [("1", "crear"), ("2", "crear")]
    assert [(item.sku, item.reason) for item in preview.rejected] == [
        ("3", "No es del proveedor 233"),
        ("999", "No está en el maestro de productos"),
    ]

    report = await many(margin_service, ["1", "2", "3", "999"], note="Promo", apply=True)

    assert report.applied and report.recompute.changed == 2
    assert margin_repository.locks == locks + 1  # one recompute for all of them
    saved = sorted(margin_repository.stored_exceptions.values(), key=lambda item: item.value)
    assert [(item.value, item.channel, item.margin, item.note) for item in saved] == [
        ("1", "food", D("0.12"), "Promo"),
        ("2", "food", D("0.12"), "Promo"),
    ]
    assert margins_of(margin_repository, "1").values["margin_list"] == D("0.12")


async def test_a_reference_with_an_exception_is_updated_not_repeated(
    margin_service, margin_repository
):
    await many(margin_service, ["1"], note="Primera", apply=True)
    (first,) = margin_repository.stored_exceptions.values()

    report = await many(margin_service, ["1", "2"], margin="15", apply=True)

    assert (report.count("actualizar"), report.count("crear")) == (1, 1)
    assert report.items[0].previous_margin == D("0.12")
    updated = margin_repository.stored_exceptions[first.id]
    # A blank note keeps the one it had.
    assert (updated.margin, updated.note) == (D("0.15"), "Primera")
    again = await many(margin_service, ["1", "2"], margin="15", apply=True)
    assert again.count("sin_cambio") == 2 and again.recompute is None
    # Another channel is another exception.
    other = await many(margin_service, ["1"], channel=None, margin="15")
    assert other.count("crear") == 1


async def test_a_list_of_references_needs_a_supplier_a_margin_and_manage(margin_service):
    with pytest.raises(InvalidInputError, match="al menos una"):
        await many(margin_service, [" ", ""])
    with pytest.raises(InvalidInputError, match="1000"):
        await many(margin_service, [str(number) for number in range(1001)])
    with pytest.raises(NotFoundError):
        await many(margin_service, ["1"], supplier_code="999")
    with pytest.raises(InvalidInputError, match="margen"):
        await many(margin_service, ["1"], margin="0")
    with pytest.raises(ForbiddenError):
        await margin_service.save_sku_exceptions(
            person(MARGIN_READER),
            supplier_code="233",
            skus=["1"],
            channel=None,
            margin="12",
            note=None,
        )
