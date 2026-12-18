"""Automatic reasons and MTS / MTO of Nivel de servicio (2026-12-18)."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from app.modules.identity.domain.principal import Principal
from app.modules.service_level.domain.automatic import (
    MTO,
    MTS,
    SalesFrequency,
    supply_type,
    supply_window,
)
from app.modules.service_level.domain.entities import LineFilters
from tests.modules.service_level.fakes import (
    NOW,
    FakeRepository,
    FakeSales,
    FakeSource,
    line,
    make_service,
)

PERSON = Principal(uuid4(), "abastecimiento@jdh.com.co", "Abastecimiento", False)
CATALOG = (
    ("AGOTADO PROVEEDOR", "PROVEEDOR"),
    ("INCUMPLIMIENTO TIEMPO DE ENTREGA (PROV)", "PROVEEDOR"),
    ("PAGO PROVEEDOR", "TESORERIA"),
    ("DESCODIFICADO", "COMERCIAL"),
    ("PENDIENTE POR ENCARGO (MTO)", "COMERCIAL"),
    ("PROMOCIONAL", "COMERCIAL"),
    ("ERROR DIGITACION", "COMERCIAL"),
)
NOVEMBER = date(2026, 11, 1)


def frequency(sku: str, months: int, short: str = "ARROZ", co: str = "003") -> SalesFrequency:
    return SalesFrequency(co, sku, months, short)


# --- MTS / MTO ---


@pytest.mark.parametrize(
    ("months", "expected"),
    [(4, MTS), (3, MTS), (2, MTO), (1, MTO), (0, MTO)],
)
def test_more_than_half_of_the_four_months_with_sales_is_made_to_stock(months, expected) -> None:
    assert supply_type(frequency("1", months)).supply_type == expected


def test_a_short_description_ending_in_taller_is_made_to_order_whatever_it_sells() -> None:
    # In SIESA the word comes glued to the code.
    glued = supply_type(frequency("1", 4, "PA1941928424 31712324TALLER"))
    spaced = supply_type(frequency("2", 4, "pa1941928424 taller "))
    pasta = supply_type(frequency("3", 4, "Fettuccine Taller de Pasta"))

    assert (glued.supply_type, glued.by_description) == (MTO, True)
    assert spaced.supply_type == MTO
    assert pasta.supply_type == MTS


def test_the_window_is_the_four_closed_months() -> None:
    assert supply_window(date(2026, 12, 18)) == (date(2026, 8, 1), date(2026, 11, 30))
    assert supply_window(date(2027, 2, 1)) == (date(2026, 10, 1), date(2027, 1, 31))


async def test_the_types_are_computed_once_a_month_and_an_empty_read_keeps_them() -> None:
    repository = FakeRepository(CATALOG)
    sales = FakeSales(frequency("1001", 4), frequency("2002", 1))
    service = make_service(repository, FakeSource(), sales=sales)

    assert await service.refresh_supply_types() == {MTS: 1, MTO: 1}
    assert await service.refresh_supply_types() is None
    assert sales.reads == [(date(2026, 7, 1), date(2026, 10, 31))]

    sales.items = []
    assert await service.refresh_supply_types(force=True) is None
    assert await repository.made_to_stock() == {("003", "1001")}


# --- automatic reasons ---


def world(*lines, sales: FakeSales | None = None):
    repository = FakeRepository(CATALOG)
    service = make_service(repository, FakeSource(*lines), sales=sales)
    return service, repository


def given(repository: FakeRepository, key: str) -> str | None:
    found = repository.line_reasons.get(key)
    return repository.reason_rows[found[0]].name if found else None


async def test_the_supplier_comes_before_made_to_order_and_promotional_before_both() -> None:
    sales = FakeSales(frequency("stock", 4))
    service, repository = world(
        # MTO (no sales) and out of stock at the supplier in November.
        line("both", sku="mto", dispatched="0"),
        # MTO only.
        line("mto", sku="mto2", dispatched="0"),
        # MTS, nothing from the supplier: no reason.
        line("stock", sku="stock", dispatched="0"),
        # A gift, out of stock too.
        line("gift", sku="mto", dispatched="0", value="0"),
        # Served: nothing to give.
        line("served", sku="mto"),
        sales=sales,
    )
    repository.supplier_codes[("003", "mto", NOVEMBER)] = {"agotado", "bajo-pedido"}

    report = await service.sync()

    assert given(repository, "both") == "AGOTADO PROVEEDOR"
    assert given(repository, "mto") == "PENDIENTE POR ENCARGO (MTO)"
    assert given(repository, "stock") is None
    assert given(repository, "gift") == "PROMOCIONAL"
    assert given(repository, "served") is None
    assert report["supply_types"] == {MTS: 1, MTO: 0}
    assert report["automatic"] == {
        "agotado-proveedor": 1,
        "pendiente-por-encargo-mto": 1,
        "promocional": 1,
    }
    assert report["promotional"] == 1
    assert repository.line_reasons["both"][2] == "Automático: NS proveedores"
    page = await service.lines(
        LineFilters(since=NOVEMBER, until=date(2026, 11, 26), supply_type=MTO), "date", False, 1, 50
    )
    assert {row.line.line_key for row in page.items} == {"both", "mto", "gift", "served"}
    assert all(row.reason_automatic for row in page.items if row.reason is not None)


@pytest.mark.parametrize(
    ("supplier", "expected"),
    [
        ("incumplido", "INCUMPLIMIENTO TIEMPO DE ENTREGA (PROV)"),
        ("bloqueo-por-cartera", "PAGO PROVEEDOR"),
        ("descodificado", "DESCODIFICADO"),
        ("bajo-pedido", "PENDIENTE POR ENCARGO (MTO)"),
    ],
)
async def test_the_supplier_reasons_are_homologated(supplier, expected) -> None:
    service, repository = world(line("a", dispatched="0"))
    repository.supplier_codes[("003", "1001", NOVEMBER)] = {supplier, "otro-motivo"}

    await service.sync()

    assert given(repository, "a") == expected


async def test_the_supplier_counts_only_in_the_same_c_o_and_month() -> None:
    service, repository = world(
        line("other-co", co="001", dispatched="0"),
        line("october", day=date(2026, 10, 20), dispatched="0"),
    )
    repository.supplier_codes[("003", "1001", NOVEMBER)] = {"agotado"}

    await service.sync()

    assert given(repository, "other-co") is None
    assert given(repository, "october") is None


async def test_no_product_is_made_to_order_before_the_types_are_computed() -> None:
    service, repository = world(line("a", dispatched="0"))

    await service.sync()

    assert given(repository, "a") is None


async def test_a_reason_given_by_a_person_is_never_replaced() -> None:
    service, repository = world(line("a", dispatched="0"), sales=FakeSales(frequency("x", 4)))
    repository.supplier_codes[("003", "1001", NOVEMBER)] = {"agotado"}
    error = repository.reason("ERROR DIGITACION")
    await repository.set_reasons(["a"], error.id, "a mano", PERSON.email, NOW)

    await service.sync()

    assert given(repository, "a") == "ERROR DIGITACION"


async def test_the_automatic_reasons_are_worked_out_again() -> None:
    sales = FakeSales(frequency("other", 4))
    service, repository = world(line("a", dispatched="0"), sales=sales)
    await service.sync()
    assert given(repository, "a") == "PENDIENTE POR ENCARGO (MTO)"

    # The supplier reports it out of stock later: the higher rule takes over.
    repository.supplier_codes[("003", "1001", NOVEMBER)] = {"agotado"}
    report = await service.refresh_automatic_reasons()
    assert given(repository, "a") == "AGOTADO PROVEEDOR"
    assert report == {"agotado-proveedor": 1}

    # The supplier's reason goes away and the product turns MTS: no rule holds any more.
    repository.supplier_codes.clear()
    sales.items = [frequency("1001", 4)]
    await service.refresh_supply_types(force=True)
    assert await service.refresh_automatic_reasons() == {"removed": 1}
    assert given(repository, "a") is None


async def test_a_reason_switched_off_does_not_apply_and_the_next_rule_does() -> None:
    service, repository = world(line("a", dispatched="0"), sales=FakeSales(frequency("x", 4)))
    repository.supplier_codes[("003", "1001", NOVEMBER)] = {"agotado"}
    await repository.update_reason(
        repository.reason("AGOTADO PROVEEDOR").id, name=None, responsible=None, is_active=False
    )

    await service.sync()

    assert given(repository, "a") == "PENDIENTE POR ENCARGO (MTO)"
