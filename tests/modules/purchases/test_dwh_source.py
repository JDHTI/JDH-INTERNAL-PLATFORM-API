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
    "is_total": False,
    "entries": Decimal(100),
    "returns": Decimal(5),
    "net": Decimal(95),
    "documents": 3,
    "orders": 2,
    "refs": 4,
    "suppliers": 1,
    "lead": Decimal("4.5"),
    "imports": Decimal(20),
    "import_costs": Decimal(7),
    "surcharges": Decimal(3),
}
TOTAL_ROW = {**GROUP_ROW, "key": None, "name": "FAMILIA SANCELA", "is_total": True}


class FakeConnection:
    def __init__(self, fail: bool = False, last: date | None = date(2026, 12, 5)) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.fail = fail
        self.last = last
        self.release: asyncio.Event | None = None

    async def fetch(self, query, *args, timeout=None, settings=None):
        if self.fail:
            raise DataProviderUnavailable("down")
        self.calls.append((query, args))
        if self.release is not None:
            await self.release.wait()
        if "ordenes_compra_pendientes" in query:
            return [PENDING_ROW]
        if "max(fecha)" in query:
            if self.last is None and "current_date - " in query:
                return [{"last": None}]  # no entries in the recent days
            return [{"last": self.last or date(2025, 3, 1)}]
        if "centros_operacion" in query:
            return [{"codigo": "001", "descripcion": "ANTIOQUIA"}]
        return [GROUP_ROW, TOTAL_ROW]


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

    rows, total = asyncio.run(source.entries(filters, date(2026, 1, 1), date(2026, 11, 30), "mes"))

    assert len(connection.calls) == 1  # the rows and their total in one read
    query, args = connection.calls[0]
    assert query.startswith("/* plataforma:compras */")
    assert "to_char(e.fecha, 'YYYY-MM') as key" in query
    assert "group by grouping sets ((to_char(e.fecha, 'YYYY-MM')), ())" in query
    # The national documents, the import entries and the cost adjustments; EDI stays out.
    assert "x.documento like 'EA-%' or x.documento like 'DE-%' or x.documento like 'EAI-%'" in (
        " ".join(query.split())
    )
    assert "x.documento like 'SBC-%'" in query and "EDI" not in query
    # The net counts the national and the imported goods; the rest comes apart.
    assert "filter (where e.origen in ('nacional', 'importacion')), 0) as net" in query
    assert "upper(x.referencia) like 'SERVICIO%'" in query
    assert args == (date(2026, 1, 1), date(2026, 11, 30), "001", "ASEO", "233", "890900161")
    assert "e.co_docto = $3" in query and "p.cod_proveedor = $5" in query
    assert len(rows) == 1
    row = rows[0]
    assert (row.key, row.net, row.returns, row.references) == ("233", Decimal(95), Decimal(5), 4)
    assert (row.imports, row.import_costs, row.surcharges) == (Decimal(20), Decimal(7), Decimal(3))
    assert row.real_lead_days == Decimal("4.5")
    assert (total.key, total.name, total.net) == (None, "Total", Decimal(95))


def test_the_entries_by_origin_and_of_one_reason() -> None:
    connection = FakeConnection()
    source = WarehousePurchaseReportSource(connection)
    filters = PurchaseFilters(origin="importacion", reason="ENTRADAS POR IMPORTACIONES")

    asyncio.run(source.entries(filters, date(2026, 1, 1), date(2026, 11, 30), "origen"))
    labels = asyncio.run(source.labels("origen"))

    query, args = connection.calls[0]
    assert "group by grouping sets ((e.origen), ())" in query
    assert "e.origen = $3" in query and "e.desc_motivo = $4" in query
    assert args[2:] == ("importacion", "ENTRADAS POR IMPORTACIONES")
    assert labels["gastos_importacion"] == "Gastos e impuestos de importación"
    assert len(connection.calls) == 1  # the origins' names need no read


def test_the_entries_of_a_warehouse_and_an_order() -> None:
    connection = FakeConnection()
    source = WarehousePurchaseReportSource(connection)
    filters = PurchaseFilters(warehouse="MDE1", document="ODC-64102")

    asyncio.run(source.entries(filters, date(2026, 11, 1), date(2026, 11, 30), "proveedor"))

    query, args = connection.calls[0]
    assert "e.bodega = $3" in query and "e.docto_orden = $4" in query
    assert args[2:] == ("MDE1", "ODC-64102")


def test_the_entries_are_kept_longer_than_the_rest() -> None:
    connection = FakeConnection()
    clock = Clock()
    source = WarehousePurchaseReportSource(
        connection, clock=clock, cache_seconds=600, entries_cache_seconds=3600
    )
    days = (PurchaseFilters(), date(2026, 1, 1), date(2026, 12, 21), "proveedor")

    asyncio.run(source.entries(*days))
    clock.now = 3000
    asyncio.run(source.entries(*days))
    assert len(connection.calls) == 1

    clock.now = 3601
    asyncio.run(source.entries(*days))
    assert len(connection.calls) == 2


def test_the_last_day_is_read_on_the_recent_days_and_then_on_all() -> None:
    connection = FakeConnection()
    assert asyncio.run(WarehousePurchaseReportSource(connection).entries_until()) == date(
        2026, 12, 5
    )
    assert len(connection.calls) == 1
    assert "between current_date - 120 and current_date" in connection.calls[0][0]

    old = FakeConnection(last=None)
    assert asyncio.run(WarehousePurchaseReportSource(old).entries_until()) == date(2025, 3, 1)
    assert len(old.calls) == 2


def test_a_read_in_flight_is_shared_and_outlives_the_request_that_gave_up() -> None:
    connection = FakeConnection()
    source = WarehousePurchaseReportSource(connection)
    days = (PurchaseFilters(), date(2026, 1, 1), date(2026, 12, 21), "proveedor")

    async def scenario():
        connection.release = asyncio.Event()
        first = asyncio.ensure_future(source.entries(*days))
        second = asyncio.ensure_future(source.entries(*days))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        first.cancel()  # the request that started the read gives up
        await asyncio.sleep(0)
        connection.release.set()
        rows, _ = await second
        connection.release = None
        again, _ = await source.entries(*days)  # from the cache
        return first.cancelled(), rows, again

    cancelled, rows, again = asyncio.run(scenario())

    assert cancelled
    assert len(connection.calls) == 1
    assert rows == again and rows[0].key == "233"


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
