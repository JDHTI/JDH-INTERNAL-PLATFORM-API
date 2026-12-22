"""Quoter adaptations of 2026-12-18: services out of the window, packaging unit, a quotation
started from a supplier or a category, the stock of references about to be added, the
optimal price of the unpriced references, BI's notice and the list update notice."""

from __future__ import annotations

import io
from datetime import timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.core.errors import InvalidInputError
from app.modules.commercial_masters.domain.products import pack_units
from app.modules.quotations.application.service import LineChange, list_name
from app.modules.quotations.domain import offer
from app.modules.quotations.domain.entities import ItemInfo, StockRow, TemporaryCustomer
from app.modules.quotations.domain.list_notice import list_notice
from tests.modules.quotations.conftest import (
    LIST_MANAGER,
    NIT,
    accepted,
    cost,
    product,
    sale,
)
from tests.modules.supplier_supports.conftest import TODAY, person


def stock(sku: str, units: str, warehouse: str = "MDE1") -> StockRow:
    return StockRow(sku, warehouse, "PRINCIPAL MEDELLIN", "001", Decimal(units), Decimal(units))


# ------------------------------------------------------------------ SIESA list name


def test_a_new_list_description_never_starts_with_the_quoter() -> None:
    # The old default, still stored in quotations waiting for validation or the load.
    assert list_name("COTIZADOR Hotel El Bosque") == "HOTEL EL BOSQUE"
    assert list_name("cotizador  cotizador Panadería") == "PANADERIA"
    assert list_name("Distribuidora Cotizador") == "DISTRIBUIDORA COTIZADOR"


# ------------------------------------------------------------------ services and pack


async def test_the_sales_window_leaves_the_services_out(service, advisor, warehouse) -> None:
    warehouse.sales[NIT].append(sale("S-FLETE", "15000", category="SERVICIOS"))

    detail = await service.create(advisor, NIT, 12)

    assert [line.sku for line in detail.lines] == ["2537"]


def test_an_empty_packaging_unit_is_one_and_a_service_has_none() -> None:
    assert pack_units(None, "ASEO") == Decimal(1)
    assert pack_units(Decimal(0), None) == Decimal(1)
    assert pack_units(Decimal(12), "ASEO") == Decimal(12)
    assert pack_units(None, "servicios") is None


async def test_a_line_without_a_packaging_factor_shows_one(service, advisor, masters) -> None:
    masters.catalog["2537"] = product(pack_factor=None)

    detail = await service.create(advisor, NIT, 12)

    assert detail.lines[0].pack_factor == Decimal(1)


# ------------------------------------------------------------------ starting products


@pytest.fixture
def listing(masters, warehouse):
    """Supplier 359 has 26278 (stock) and 27000 (none); 28000 is a service."""

    masters.listing = {
        "26278": ("359", "LICORES"),
        "27000": ("359", "LICORES"),
        "28000": ("359", "SERVICIOS"),
        "29000": ("400", "ASEO"),
    }
    warehouse.item_rows["27000"] = ItemInfo("27000", "Sin existencia", "UNID", Decimal(19), "359")
    warehouse.item_rows["29000"] = ItemInfo(
        "29000", "Jabon", "UNID", Decimal(19), "400", category="ASEO"
    )
    warehouse.stock_rows = [stock("26278", "5"), stock("29000", "8"), stock("2537", "3")]
    return masters.listing


async def test_a_quotation_starts_with_the_stocked_products_of_a_supplier(
    service, advisor, listing
) -> None:
    detail = await service.create(advisor, NIT, 12, initial_supplier_codes=["359"])

    by_sku = {line.sku: line for line in detail.lines}
    # The history plus the supplier's stocked products; no product without stock, no service.
    assert set(by_sku) == {"2537", "26278"}
    assert by_sku["2537"].origin == "historico" and by_sku["26278"].origin == "agregado"


async def test_a_quotation_starts_with_the_products_of_several_suppliers(
    service, advisor, listing
) -> None:
    """2026-12-22: as many suppliers as the advisor wants, not only one."""

    async def start(*codes: str) -> list[str]:
        detail = await service.create(
            advisor, NIT, 12, with_history=False, initial_supplier_codes=codes
        )
        return sorted(line.sku for line in detail.lines)

    assert await start("359", " 400 ", "359", "") == ["26278", "29000"]
    # One with nothing to bring does not stop the others.
    assert await start("999", "400") == ["29000"]


async def test_what_the_customer_already_bought_comes_with_its_last_sale(
    service, advisor, listing, warehouse
) -> None:
    """2026-12-22: also without history, only for the products that start the quotation."""

    warehouse.sales[NIT] = [sale(), sale("29000", "7000", supplier_code="400", category="ASEO")]

    detail = await service.create(
        advisor, NIT, 12, with_history=False, initial_supplier_codes=["359", "400"]
    )
    by_sku = {line.sku: line for line in detail.lines}

    # 2537 was sold too, but it was not asked for.
    assert set(by_sku) == {"26278", "29000"}
    bought, new = by_sku["29000"], by_sku["26278"]
    assert bought.last_price == Decimal(7000) and bought.last_sale_date is not None
    assert bought.sales_in_window == 4 and new.last_price is None
    assert bought.origin == new.origin == "agregado"

    refreshed = await service.refresh(advisor, detail.quotation.id, detail.quotation.version)
    again = {line.sku: line for line in refreshed.lines}
    assert set(again) == {"26278", "29000"} and again["29000"].last_price == Decimal(7000)


async def test_a_reference_added_later_brings_its_last_sale_and_keeps_it(
    service, advisor, listing, warehouse
) -> None:
    detail = await service.create(advisor, NIT, 12, with_history=False)
    warehouse.sales[NIT] = [sale(), sale("29000", "7000", supplier_code="400", category="ASEO")]

    added, _ = await service.add_lines(advisor, detail.quotation.id, 1, ["29000", "26278"])
    by_sku = {line.sku: line for line in added.lines}
    assert by_sku["29000"].last_price == Decimal(7000) and by_sku["26278"].last_price is None
    assert by_sku["29000"].origin == "agregado"

    # Revalidated as it is stored: the sale is not lost.
    again, _ = await service.add_lines(
        advisor, detail.quotation.id, added.quotation.version, ["29000"]
    )
    line = next(line for line in again.lines if line.sku == "29000")
    assert line.last_price == Decimal(7000) and line.origin == "agregado"


async def test_several_suppliers_without_stock_or_over_the_cap_are_refused(
    service, advisor, listing, warehouse
) -> None:
    service.max_lines = 1
    with pytest.raises(InvalidInputError, match="Los proveedores 359, 400 tienen 2 productos"):
        await service.create(
            advisor, NIT, 12, with_history=False, initial_supplier_codes=["359", "400"]
        )
    warehouse.stock_rows = []
    with pytest.raises(InvalidInputError, match="Ningún producto de los proveedores 359, 400"):
        await service.create(advisor, NIT, 12, initial_supplier_codes=["359", "400"])
    many = [str(code) for code in range(51)]
    with pytest.raises(InvalidInputError, match="hasta 50 proveedores"):
        await service.create(advisor, NIT, 12, initial_supplier_codes=many)
    with pytest.raises(InvalidInputError, match="No hay productos activos de los 5 proveedores"):
        await service.create(advisor, NIT, 12, initial_supplier_codes=many[:5])


async def test_a_quotation_starts_with_a_category_even_without_history(
    service, advisor, listing
) -> None:
    detail = await service.create(advisor, NIT, 12, with_history=False, initial_category="ASEO")

    assert [line.sku for line in detail.lines] == ["29000"]


async def test_a_temporary_customer_starts_with_a_category_of_its_center(
    service, advisor, listing
) -> None:
    detail = await service.create(
        advisor,
        None,
        12,
        temporary_customer=TemporaryCustomer("Espiga", "Panaderia La Espiga SAS"),
        billing_center_code="001",
        initial_category="ASEO",
    )

    assert [line.sku for line in detail.lines] == ["29000"]
    assert detail.lines[0].origin == "agregado"
    assert detail.quotation.line_count == 1


async def test_the_starting_products_are_checked(service, advisor, listing, warehouse) -> None:
    with pytest.raises(InvalidInputError, match="uno solo"):
        await service.create(
            advisor, NIT, 12, initial_supplier_codes=["359"], initial_category="ASEO"
        )
    with pytest.raises(InvalidInputError, match="No hay productos activos"):
        await service.create(advisor, NIT, 12, initial_supplier_codes=["999"])
    warehouse.stock_rows = []
    with pytest.raises(InvalidInputError, match="existencia"):
        await service.create(advisor, NIT, 12, initial_category="LICORES")


async def test_too_many_starting_products_are_refused(service, advisor, listing, warehouse) -> None:
    warehouse.stock_rows.append(stock("27000", "2"))
    service.max_lines = 1

    # The category's own stocked products are over the cap.
    with pytest.raises(InvalidInputError, match="LICORES tiene 2 productos.*admite máximo 1"):
        await service.create(advisor, NIT, 12, initial_category="LICORES", with_history=False)
    # One of the supplier's under the cap, but the history fills it.
    service.max_lines = 2
    with pytest.raises(InvalidInputError, match="3 referencias; el máximo es 2"):
        await service.create(advisor, NIT, 12, initial_supplier_codes=["359"])


# ------------------------------------------------------------------ stock check


async def test_the_stock_of_references_to_add_is_read_in_the_quotation_warehouses(
    service, advisor, warehouse
) -> None:
    quotation = (await service.create(advisor, NIT, 12)).quotation
    warehouse.stock_rows = [
        stock("26278", "4"),
        stock("26278", "2", "MDE3"),
        stock("27000", "9", "BTA9"),
    ]

    found = await service.stock_check(advisor, quotation.id, ["26278", "27000", " "])

    assert found["26278"].on_hand == Decimal(6) and found["26278"].warehouses == 2
    # 27000 only has stock in Bogotá, which this customer is not priced from.
    assert found["27000"] is None
    with pytest.raises(InvalidInputError, match="referencias a revisar"):
        await service.stock_check(advisor, quotation.id, [])


# ------------------------------------------------------------------ unpriced references


async def _with_new_reference(service, advisor, warehouse, masters):
    warehouse.cost_rows["26278"] = cost("26278", inventory="1000")
    masters.catalog["26278"] = product("26278", description="Ginebra")
    created = await service.create(advisor, NIT, 12)
    detail, _ = await service.add_lines(
        advisor, created.quotation.id, created.quotation.version, ["26278"]
    )
    return detail


async def test_a_new_reference_without_price_is_reported_and_takes_its_optimal_price(
    service, advisor, warehouse, masters
) -> None:
    detail = await _with_new_reference(service, advisor, warehouse, masters)
    new = next(line for line in detail.lines if line.sku == "26278")
    assert new.new_price is None and new.optimal_price is not None

    pending = await service.unpriced_lines(advisor, detail.quotation.id)
    # The history's line has its last price: the offer carries it; the new one would not go.
    assert [line.sku for line in pending] == ["26278"]

    applied, skipped = await service.apply_optimal(
        advisor, detail.quotation.id, detail.quotation.version
    )

    line = next(line for line in applied.lines if line.sku == "26278")
    assert line.new_price == new.optimal_price.to_integral_value() and skipped == ()
    assert await service.unpriced_lines(advisor, detail.quotation.id) == []
    with pytest.raises(InvalidInputError, match="Todas las referencias tienen precio"):
        await service.apply_optimal(advisor, detail.quotation.id, applied.quotation.version)


async def test_a_new_reference_is_never_lost_from_the_offer_or_the_list(
    service, advisor, warehouse, masters
) -> None:
    """Without the advisor pricing it, a new reference goes in the offer at its optimal price,
    and asking for the list saves that price, so the list carries what the customer saw."""

    detail = await _with_new_reference(service, advisor, warehouse, masters)
    new = next(line for line in detail.lines if line.sku == "26278")
    optimal = new.optimal_price.to_integral_value(rounding="ROUND_UP")
    quotation_id = detail.quotation.id
    priced, _ = await service.update_lines(
        advisor, quotation_id, detail.quotation.version, [LineChange("2537", Decimal(4700))]
    )

    document = offer.offer_document(await service.get(advisor, quotation_id), TODAY)

    row = next(row for row in document.rows if row.reference == "26278")
    assert row.price == optimal
    version = await accepted(service, advisor, quotation_id, priced.quotation.version)
    pending = await service.confirm(
        advisor,
        quotation_id,
        version,
        list_action=None,
        new_list_name=None,
        activation_date=None,
    )
    line = next(line for line in pending.lines if line.sku == "26278")
    assert line.new_price == optimal and line.new_margin_pct is not None
    assert pending.quotation.changed_count == 2


async def test_a_reference_without_cost_cannot_take_an_optimal_price(
    service, advisor, warehouse
) -> None:
    created = await service.create(advisor, NIT, 12)
    detail, _ = await service.add_lines(
        advisor, created.quotation.id, created.quotation.version, ["26278"]
    )

    with pytest.raises(InvalidInputError, match="a mano"):
        await service.apply_optimal(advisor, detail.quotation.id, detail.quotation.version)


# ------------------------------------------------------------------ offer quantity


async def test_the_offer_workbook_carries_an_empty_quantity_without_quantities(
    service, advisor
) -> None:
    created = await service.create(advisor, NIT, 12)
    await service.update_lines(
        advisor,
        created.quotation.id,
        created.quotation.version,
        [LineChange("2537", Decimal(4700))],
    )

    file = await service.offer_file(advisor, created.quotation.id)

    sheet = load_workbook(io.BytesIO(file.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    header = next(index for index, row in enumerate(rows) if row and row[0] == "Referencia")
    assert rows[header][-1] == "Cantidad"
    assert rows[header + 1][0] == "2537" and rows[header + 1][-1] is None


# ------------------------------------------------------------------ BI's notice


async def test_bi_hears_of_a_quotation_sent_to_validation(service, advisor, notifier) -> None:
    created = await service.create(advisor, NIT, 12)
    priced, _ = await service.update_lines(
        advisor,
        created.quotation.id,
        created.quotation.version,
        [LineChange("2537", Decimal(4700))],
    )
    version = await accepted(service, advisor, created.quotation.id, priced.quotation.version)

    await service.confirm(
        advisor,
        created.quotation.id,
        version,
        list_action=None,
        new_list_name=None,
        activation_date=None,
    )

    (sent,) = notifier.sent
    assert sent["type"] == "cotizaciones.solicitud-lista"
    assert sent["params"] == {"quotation_id": str(created.quotation.id)}
    assert "HOTEL EL BOSQUE" in sent["title"] and sent["actor"].email == advisor.email


async def test_bi_hears_of_a_list_update_and_a_failed_notice_does_not_undo_it(
    service, notifier
) -> None:
    lister = person(LIST_MANAGER)
    created = await service.create_list_update(lister, price_list_id="10U")
    priced, _ = await service.update_lines(
        lister, created.quotation.id, created.quotation.version, [LineChange("2537", Decimal(4700))]
    )
    notifier.down = True

    pending = await service.confirm(
        lister,
        created.quotation.id,
        priced.quotation.version,
        list_action=None,
        new_list_name=None,
        activation_date=TODAY + timedelta(days=1),
    )

    assert pending.quotation.status == "pendiente_validacion" and notifier.sent == []
    notifier.down = False
    back = await service.return_to_draft(
        lister, created.quotation.id, pending.quotation.version, None
    )
    await service.confirm(
        lister,
        created.quotation.id,
        back.quotation.version,
        list_action=None,
        new_list_name=None,
        activation_date=TODAY + timedelta(days=1),
    )
    (sent,) = notifier.sent
    assert sent["type"] == "listas.solicitud-actualizacion"
    assert "MAYORISTAS CENTRO" in sent["title"]


# ------------------------------------------------------------------ list update notice


async def test_the_list_notice_tells_what_changes_and_what_stays(service, warehouse) -> None:
    lister = person(LIST_MANAGER)
    warehouse.item_rows["31000"] = ItemInfo("31000", "Nuevo", "UNID", Decimal(19), "359")
    created = await service.create_list_update(lister, price_list_id="10U")
    priced, _ = await service.update_lines(
        lister, created.quotation.id, created.quotation.version, [LineChange("2537", Decimal(4700))]
    )
    added, _ = await service.add_lines(
        lister, created.quotation.id, priced.quotation.version, ["31000"]
    )
    await service.update_lines(
        lister, created.quotation.id, added.quotation.version, [LineChange("31000", Decimal(900))]
    )
    detail = await service.get(lister, created.quotation.id)

    notice = list_notice(detail, TODAY)

    by_reference = {row.reference: row for row in notice.rows}
    assert by_reference["2537"].status == "cambia"
    assert by_reference["2537"].current_price == Decimal(4568)
    assert by_reference["31000"].status == "nueva"
    # The $1 placeholder has no price at all: it does not go.
    assert "26278" not in by_reference
    assert notice.rows[0].status == "cambia" and (notice.changed, notice.new) == (1, 1)

    file = await service.list_notice_file(lister, created.quotation.id)
    sheet = load_workbook(io.BytesIO(file.content)).active
    assert sheet["A1"].value == "Actualización de lista de precios"
    assert file.filename.startswith("Actualizacion lista de precios MAYORISTAS CENTRO")


async def test_the_list_notice_is_only_for_a_list_update(service, advisor) -> None:
    created = await service.create(advisor, NIT, 12)

    with pytest.raises(InvalidInputError, match="Actualización de listas"):
        await service.list_notice_file(advisor, created.quotation.id)
