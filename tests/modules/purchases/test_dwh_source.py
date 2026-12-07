"""The warehouse reads of the purchases views."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderUnavailable
from app.modules.purchases.domain.entities import PurchaseFilters
from app.modules.purchases.infrastructure.dwh_source import (
    WarehousePurchaseReportSource,
    pending_from_row,
)

PENDING_ROW = {
    "estado": "Parcial",
    "nro_orden": "ODC-64102",
    "co_docto": "1",
    "bodega": "MDE1",
    "referencia": "8160",
    "cant_ordenada": Decimal(10),
    "cant_entrada": Decimal(4),
    "cant_pendiente": Decimal(6),
    "fecha_orden": date(2026, 11, 3),
    "valor_neto": Decimal(1190),
    "valor_impuestos": Decimal(190),
    "valor_neto_pendiente": Decimal(714),
    "nit_proveedor_orden": "890900161-6",
    "razon_social_proveedor_orden": "PRODUCTOS FAMILIA S.A.",
    "dias_desde_orden": 34,
    "sku": None,
    "descripcion": "Toalla",
    "cod_proveedor": "233",
    "proveedor": "FAMILIA SANCELA",
    "categoria": "ASEO",
    "subcategoria": None,
    "linea": "PAPEL",
    "fabricante": "FAM",
}

GROUP_ROW = {
    "key": "233",
    "name": "FAMILIA SANCELA",
    "entries": Decimal(100),
    "returns": Decimal(5),
    "net": Decimal(95),
    "documents": 3,
    "orders": 2,
    "refs": 4,
    "suppliers": 1,
    "lead": Decimal("4.5"),
}


class FakeConnection:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.fail = fail

    async def fetch(self, query, *args, timeout=None, settings=None):
        if self.fail:
            raise DataProviderUnavailable("down")
        self.calls.append((query, args))
        if "ordenes_compra_pendientes" in query:
            return [PENDING_ROW]
        if "max(fecha)" in query:
            return [{"last": date(2026, 12, 5)}]
        if "centros_operacion" in query:
            return [{"codigo": "001", "descripcion": "ANTIOQUIA"}]
        return [GROUP_ROW]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_pending_line_is_valued_before_vat_for_what_is_still_to_arrive() -> None:
    line = pending_from_row(PENDING_ROW)

    assert line.value == Decimal(600)  # (1190 − 190) × 6 / 10
    assert line.value_with_tax == Decimal(714)
    assert (line.co, line.nit, line.days, line.bucket) == ("001", "890900161", 34, "31-60")
    assert line.product.sku == "8160"  # the order's reference when the master has none


def test_the_pending_photo_is_read_once_while_it_lasts() -> None:
    connection = FakeConnection()
    clock = Clock()
    source = WarehousePurchaseReportSource(connection, clock=clock)

    asyncio.run(source.pending_lines())
    lines, _ = asyncio.run(source.pending_lines())
    assert len(connection.calls) == 1 and len(lines) == 1

    clock.now = 601
    asyncio.run(source.pending_lines())
    assert len(connection.calls) == 2


def test_the_entries_query_binds_the_filters_and_counts_ea_and_de() -> None:
    connection = FakeConnection()
    source = WarehousePurchaseReportSource(connection)
    filters = PurchaseFilters(co="001", category="ASEO", supplier="233", nit="890900161")

    rows = asyncio.run(source.entry_groups(filters, date(2026, 1, 1), date(2026, 11, 30), "mes"))

    query, args = connection.calls[0]
    assert query.startswith("/* plataforma:compras */")
    assert "to_char(e.fecha, 'YYYY-MM') as key" in query
    assert "e.documento like 'EA-%' or e.documento like 'DE-%'" in query
    assert args == (date(2026, 1, 1), date(2026, 11, 30), "001", "ASEO", "233", "890900161")
    assert "e.co_docto = $3" in query and "p.cod_proveedor = $5" in query
    row = rows[0]
    assert (row.key, row.net, row.returns, row.references) == ("233", Decimal(95), Decimal(5), 4)
    assert row.real_lead_days == Decimal("4.5")


def test_the_entries_of_a_warehouse_and_an_order() -> None:
    connection = FakeConnection()
    source = WarehousePurchaseReportSource(connection)
    filters = PurchaseFilters(warehouse="MDE1", document="ODC-64102")

    asyncio.run(source.entry_totals(filters, date(2026, 11, 1), date(2026, 11, 30)))

    query, args = connection.calls[0]
    assert "e.bodega = $3" in query and "e.docto_orden = $4" in query
    assert args[2:] == ("MDE1", "ODC-64102")


def test_the_labels_of_centers_and_nothing_for_suppliers() -> None:
    source = WarehousePurchaseReportSource(FakeConnection())

    assert asyncio.run(source.labels("co")) == {"001": "ANTIOQUIA"}
    assert asyncio.run(source.labels("proveedor")) == {}


def test_a_warehouse_failure_is_a_dependency_error() -> None:
    source = WarehousePurchaseReportSource(FakeConnection(fail=True))

    with pytest.raises(DependencyUnavailableError):
        asyncio.run(source.pending_lines())


def test_the_schema_must_be_an_identifier() -> None:
    with pytest.raises(ValueError):
        WarehousePurchaseReportSource(FakeConnection(), schema="consumo; drop")
