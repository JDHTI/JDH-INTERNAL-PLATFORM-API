"""The warehouse queries of Inventarios: parameters, joins only when filtered, the cache."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderUnavailable
from app.modules.inventory.domain.entities import InventoryFilters, Window
from app.modules.inventory.infrastructure.dwh_source import DISCOUNT_SKU, WarehouseStockSource

WINDOW = Window(date(2026, 9, 8), date(2026, 12, 6), 90, 74)


def _row(key, co=None, name=None, value="9871", cost="32214") -> dict:
    return {
        "key": key,
        "co": co,
        "name": name,
        "seg_bp": Decimal("9367"),
        "seg_bsp": Decimal("217"),
        "seg_promocional": Decimal("229"),
        "seg_otras": Decimal("286"),
        "value": Decimal(value),
        "cost": Decimal(cost),
        "with_stock": 4033,
        "out_of_stock": 1001,
        "overstock": 1150,
        "overstock_value": Decimal("2397"),
        "no_sales": 779,
        "no_sales_value": Decimal("392"),
    }


class FakeConnection:
    def __init__(self, fail: bool = False, rows: list[dict] | None = None) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.fail = fail
        self.rows = rows or [_row("001", co="001")]

    async def fetch(self, query, *args, timeout=None, settings=None):
        if self.fail:
            raise DataProviderUnavailable("down")
        self.calls.append((query, args))
        if "from consumo.centros_operacion" in query:
            return [{"codigo": "001", "descripcion": "ANTIOQUIA"}]
        if "from consumo.bodegas b\n" in query or query.rstrip().endswith("consumo.bodegas b"):
            return [
                {
                    "codigo": "MDE25",
                    "descripcion": "CAVA LISTO EL POLLO",
                    "co": "001",
                    "estado": "Activo",
                    "segment": "otras",
                    "has_stock": True,
                }
            ]
        if "as with_stock" in query:
            return self.rows
        return []


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_the_centers_query_binds_every_value_and_reads_the_rows() -> None:
    connection = FakeConnection()
    source = WarehouseStockSource(connection)

    totals = asyncio.run(source.groups(InventoryFilters(co="001"), WINDOW, "co"))

    query, args = connection.calls[0]
    assert query.startswith("/* plataforma:inventarios */")
    assert DISCOUNT_SKU in args and date(2026, 9, 8) in args and "001" in args
    assert ["bp", "bsp", "otras"] in args and [] in args  # segments and no single warehouses
    assert 90 in args and 60 in args  # calendar days and the overstock threshold
    assert "join consumo.productos pf" not in query and "consumo.clientes" not in query
    assert "b.codigo = v.cod_bodega" in query  # the sales' center is the warehouse's
    assert "v.cod_bodega = any(" in query  # the sales of the chosen warehouses only
    row = totals[0]
    assert (row.key, row.co, row.name) == ("001", "001", "ANTIOQUIA")
    assert row.stock == Decimal("9871") and row.out_of_stock == 1001
    assert row.stock_by_segment["promocional"] == Decimal("229")


def test_by_warehouse_each_row_is_a_chosen_warehouse() -> None:
    connection = FakeConnection(rows=[_row("MDE25", co="001", value="60", cost="1")])
    source = WarehouseStockSource(connection)
    filters = InventoryFilters(segments=("bp",), warehouses=("MDE25",))

    totals = asyncio.run(source.groups(filters, WINDOW, "bodega"))

    query, args = connection.calls[0]
    assert "i.bodega = any(" in query  # the stock of the other warehouses is left out
    assert "group by co, bodega, producto_key" in query
    assert ["bp"] in args and ["MDE25"] in args
    row = totals[0]
    assert (row.key, row.co, row.name, row.segment) == (
        "MDE25",
        "001",
        "CAVA LISTO EL POLLO",
        "otras",
    )


def test_product_breakdowns_group_by_the_master() -> None:
    connection = FakeConnection(rows=[_row("399", name="UNILEVER ANDINA S.A"), _row(None)])
    source = WarehouseStockSource(connection)

    totals = asyncio.run(source.groups(InventoryFilters(), WINDOW, "proveedor"))

    query, _ = connection.calls[0]
    assert "select p.cod_proveedor as key" in query and "max(p.proveedor)" in query
    assert [(row.key, row.name) for row in totals] == [("399", "UNILEVER ANDINA S.A"), (None, None)]


def test_product_and_channel_filters_join_their_masters() -> None:
    connection = FakeConnection()
    source = WarehouseStockSource(connection)
    filters = InventoryFilters(category="ALIMENTOS", supplier="P1", channel="RESTAURANTES")

    asyncio.run(source.groups(filters, WINDOW, "co"))

    query, args = connection.calls[0]
    assert query.count("join consumo.productos pf") == 2  # stock and sales
    assert "pf.categoria = $1" in query and "pf.cod_proveedor = $2" in query
    assert "join consumo.clientes c" in query and "RESTAURANTES" in args


def test_working_days_go_to_the_query_when_asked() -> None:
    connection = FakeConnection()
    source = WarehouseStockSource(connection)

    asyncio.run(source.groups(InventoryFilters(basis="habiles"), WINDOW, "co"))

    assert 74 in connection.calls[0][1]


def test_answers_are_kept_until_they_expire() -> None:
    connection = FakeConnection()
    clock = Clock()
    source = WarehouseStockSource(connection, cache_seconds=600, clock=clock)

    asyncio.run(source.groups(InventoryFilters(), WINDOW, "co"))
    asyncio.run(source.groups(InventoryFilters(), WINDOW, "co"))
    assert len(connection.calls) == 2  # the breakdown and the centers' names, once

    clock.now = 601
    asyncio.run(source.groups(InventoryFilters(), WINDOW, "co"))
    assert len(connection.calls) == 4


def test_the_items_query_filters_by_status_and_search() -> None:
    connection = FakeConnection()
    source = WarehouseStockSource(connection)

    page = asyncio.run(
        source.items(
            InventoryFilters(),
            WINDOW,
            by_warehouse=True,
            status="normal",
            search="50%_off",
            sort="days",
            descending=False,
            offset=0,
            limit=20,
        )
    )

    query, args = connection.calls[0]
    assert page.total == 0 and page.items == []
    assert "%50\\%\\_off%" in args
    assert "order by days asc nulls last" in query
    assert query.count("not (") >= 3  # none of the other statuses


def test_the_options_list_the_warehouses_with_their_segment() -> None:
    source = WarehouseStockSource(FakeConnection())

    options = asyncio.run(source.options())

    assert [(store.code, store.segment, store.has_stock) for store in options.warehouses] == [
        ("MDE25", "otras", True)
    ]


def test_a_warehouse_failure_is_a_dependency_error() -> None:
    source = WarehouseStockSource(FakeConnection(fail=True))

    with pytest.raises(DependencyUnavailableError):
        asyncio.run(source.options())


def test_the_schema_must_be_an_identifier() -> None:
    with pytest.raises(ValueError):
        WarehouseStockSource(FakeConnection(), schema="consumo; drop")
