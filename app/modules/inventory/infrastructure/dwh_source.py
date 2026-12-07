"""Today's stock and the sales of a window, read live from the warehouse.

- ``consumo.inventario_fecha``: the stock photo by warehouse and reference (SIESA «Existencia a
  la fecha por bodega»), refreshed Mon-Sat at 07:00, 10:00, 14:00 and 16:00 by the sequences
  ``abastecimiento`` and ``inventario_intradia``. Its operation center is the warehouse's.
- ``consumo.ventas``: the invoiced lines; their operation center is the one of the warehouse
  that dispatched (``cod_bodega`` → ``consumo.bodegas.co``).
- ``consumo.bodegas`` for the warehouses' segment (the same «BP», «BSP» and PROMOCIONES groups
  ``inventario_fecha`` carries: 0 differences in 270 warehouses on 2026-12-07),
  ``consumo.productos`` for the product filters and groups, ``consumo.clientes`` for the
  channel and ``consumo.centros_operacion`` for the names.

Measured on 2026-12-07: a breakdown reads in 1.3-3.6 s. Answers are kept ``cache_seconds`` and at
most two queries run at once (the warehouse has two cores and BI shares it).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.inventory.domain.entities import (
    BY_CATEGORY,
    BY_CO,
    BY_LINE,
    BY_MANUFACTURER,
    BY_SUBCATEGORY,
    BY_SUPPLIER,
    BY_WAREHOUSE,
    SEGMENT_BP,
    SEGMENT_BSP,
    SEGMENT_OTHER,
    SEGMENT_PROMOTIONAL,
    SEGMENTS,
    STATUS_NO_SALES,
    STATUS_NORMAL,
    STATUS_OUT_OF_STOCK,
    STATUS_OVERSTOCK,
    ZERO,
    GroupTotals,
    InventoryFilters,
    ItemPage,
    ItemRow,
    Options,
    ProductGroup,
    Warehouse,
    Window,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The commercial-discount article: a credit note SIESA books as a sale line, not a sale.
DISCOUNT_SKU = "NC530535"
_TAG = "/* plataforma:inventarios */"


def _segment(classification: str, promotional: str) -> str:
    return f"""case when {classification} = 'BP' then '{SEGMENT_BP}'
         when {classification} = 'BSP' then '{SEGMENT_BSP}'
         when {promotional} then '{SEGMENT_PROMOTIONAL}'
         else '{SEGMENT_OTHER}' end"""


_STOCK_SEGMENT = _segment("i.clasificacion_bodega", "i.bodega_promocional")
_WAREHOUSE_SEGMENT = _segment("b.clasificacion_bodega", "b.promocional = 'Si'")

# The product column each product breakdown groups by.
_PRODUCT_DIMENSIONS = {
    BY_CATEGORY: "p.categoria",
    BY_SUBCATEGORY: "p.subcategoria",
    BY_LINE: "p.linea",
    BY_MANUFACTURER: "p.fabricante",
    BY_SUPPLIER: "p.cod_proveedor",
}

_ITEM_SORTS = {
    "value": "item.value",
    "cost": "item.cost",
    "days": "days",
    "qty": "item.qty",
    "co": "item.co",
    "warehouse": "item.bodega",
    "sku": "p.sku",
    "description": "p.descripcion",
}


class _Params:
    """Positional parameters of an asyncpg query, numbered as they are added."""

    def __init__(self) -> None:
        self.values: list[Any] = []

    def add(self, value: Any) -> str:
        self.values.append(value)
        return f"${len(self.values)}"


def _decimal(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _segments(row: Mapping) -> dict[str, Decimal]:
    return {segment: _decimal(row[f"seg_{segment}"]) for segment in SEGMENTS}


class WarehouseStockSource:
    """The stock and sales queries of Inventarios, over ``consumo``."""

    def __init__(
        self,
        connection: DataProviderConnection,
        schema: str = "consumo",
        timeout: float = 25.0,
        cache_seconds: float = 600.0,
        max_concurrent: int = 2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query (the proxy cuts at 30 s).
            cache_seconds (float): Seconds an answer is kept.
            max_concurrent (int): Queries at once.
            clock (Callable[[], float]): Monotonic seconds, for tests.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError(f"Invalid identifier: {schema}")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout
        self.cache_seconds = cache_seconds
        self._gate = asyncio.Semaphore(max(1, max_concurrent))
        self._clock = clock
        self._cache: dict[tuple, tuple[float, Any]] = {}

    async def _fetch(self, query: str, *args):
        async with self._gate:
            try:
                return await self.connection.fetch(
                    f"{_TAG}\n{query}", *args, timeout=self.timeout, settings={"jit": "off"}
                )
            except DataProviderUnavailable as exc:
                raise DependencyUnavailableError(
                    "No se pudo leer el inventario del DWH; intenta de nuevo en un momento"
                ) from exc

    async def _cached(self, key: tuple, load: Callable[[], Awaitable[Any]]) -> Any:
        now = self._clock()
        found = self._cache.get(key)
        if found is not None and found[0] > now:
            return found[1]
        value = await load()
        self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
        self._cache[key] = (now + self.cache_seconds, value)
        return value

    # --- Queries ---

    def _items_sql(
        self, filters: InventoryFilters, window: Window, params: _Params, by_warehouse: bool
    ) -> str:
        """The CTE ``item``: one row per operation center (or warehouse) and reference with
        stock or sales.

        The stock and the sales are the chosen warehouses' (the sales they dispatched); the
        segments of the stock are always all four, for the breakdown by segment.
        """

        schema = self.schema
        product_filters = []
        for column, value in (
            ("categoria", filters.category),
            ("subcategoria", filters.subcategory),
            ("linea", filters.line),
            ("fabricante", filters.manufacturer),
            ("cod_proveedor", filters.supplier),
        ):
            if value is not None:
                product_filters.append(f"pf.{column} = {params.add(value)}")
        products = (
            f"join {schema}.productos pf on pf.producto_key = {{key}} and "
            + " and ".join(product_filters)
            if product_filters
            else ""
        )
        stock_where = ["i.existencia <> 0"]
        sales_where = [
            f"v.fecha between {params.add(window.since)} and {params.add(window.until)}",
            f"coalesce(v.sku, '') <> {params.add(DISCOUNT_SKU)}",
        ]
        if filters.co is not None:
            co = params.add(filters.co)
            stock_where.append(f"i.co_bodega = {co}")
            sales_where.append(f"b.co = {co}")
        channel = ""
        if filters.channel is not None:
            channel = (
                f"join {schema}.clientes c on c.cliente_key = v.cliente_key "
                f"and c.canal = {params.add(filters.channel)}"
            )
        segments = params.add(list(filters.segments))
        warehouses = params.add(list(filters.warehouses))
        chosen = f"(segment = any({segments}::text[]) or bodega = any({warehouses}::text[]))"
        # The sales are always the ones the chosen warehouses dispatched, so both sides
        # measure the same warehouses; by warehouse, the others' stock is left out too.
        sales_where.append(
            f"({_WAREHOUSE_SEGMENT} = any({segments}::text[]) "
            f"or v.cod_bodega = any({warehouses}::text[]))"
        )
        if by_warehouse:
            stock_where.append(
                f"({_STOCK_SEGMENT} = any({segments}::text[]) "
                f"or i.bodega = any({warehouses}::text[]))"
            )
        keys = "co, bodega, producto_key" if by_warehouse else "co, producto_key"
        sales_warehouse = "v.cod_bodega" if by_warehouse else "null::text"
        stock_join = "x.co = s.co and x.producto_key = s.producto_key" + (
            " and x.bodega = s.bodega" if by_warehouse else ""
        )
        segment_sums = ",\n".join(
            f"sum(value) filter (where segment = '{segment}') as seg_{segment}"
            for segment in SEGMENTS
        )
        segment_items = ",\n".join(
            f"coalesce(s.seg_{segment}, 0) as seg_{segment}" for segment in SEGMENTS
        )
        return f"""
with inv as (
  select i.co_bodega as co, i.bodega, i.producto_key, {_STOCK_SEGMENT} as segment,
         sum(i.existencia) as qty, sum(i.costo_prom_tot_ins) as value
  from {schema}.inventario_fecha i {products.format(key="i.producto_key")}
  where {" and ".join(stock_where)}
  group by 1, 2, 3, 4),
stock as (
  select {keys if by_warehouse else "co, null::text as bodega, producto_key"}, {segment_sums},
         coalesce(sum(value) filter (where {chosen}), 0) as value,
         coalesce(sum(qty) filter (where {chosen}), 0) as qty
  from inv group by {keys}),
sal as (
  select b.co, {sales_warehouse} as bodega, v.producto_key, sum(v.costo) as cost,
         sum(v.cantidad) as qty, max(v.fecha) as last_sale
  from {schema}.ventas v
  join {schema}.bodegas b on b.codigo = v.cod_bodega
  {products.format(key="v.producto_key")} {channel}
  where {" and ".join(sales_where)}
  group by 1, 2, 3),
item as (
  select coalesce(s.co, x.co) as co, coalesce(s.bodega, x.bodega) as bodega,
         coalesce(s.producto_key, x.producto_key) as producto_key,
         {segment_items},
         coalesce(s.value, 0) as value, coalesce(s.qty, 0) as qty,
         coalesce(x.cost, 0) as cost, coalesce(x.qty, 0) as qty_sold, x.last_sale
  from stock s full join sal x on {stock_join})"""

    @staticmethod
    def _conditions(days: str, threshold: str) -> dict[str, str]:
        """The status of a reference, as :func:`item_status` decides it."""

        out = "item.cost > 0 and item.qty <= 0"
        no_sales = "item.value > 0 and item.qty_sold <= 0"
        over = (
            f"item.value > 0 and item.cost > 0 and item.qty > 0 "
            f"and item.value * {days} >= {threshold} * item.cost"
        )
        return {
            STATUS_OUT_OF_STOCK: out,
            STATUS_NO_SALES: f"not ({out}) and {no_sales}",
            STATUS_OVERSTOCK: f"not ({out}) and not ({no_sales}) and {over}",
        }

    async def groups(self, filters: InventoryFilters, window: Window, by: str) -> list[GroupTotals]:
        """The sums of each row of a breakdown, named."""

        async def load():
            params = _Params()
            by_warehouse = by == BY_WAREHOUSE
            base = self._items_sql(filters, window, params, by_warehouse)
            days = params.add(window.days(filters.basis))
            threshold = params.add(filters.overstock_days)
            status = self._conditions(days, threshold)
            if by == BY_CO:
                key, co, name, join = "item.co", "item.co", "null::text", ""
            elif by_warehouse:
                key, co, name, join = "item.bodega", "item.co", "null::text", ""
            else:
                column = _PRODUCT_DIMENSIONS[by]
                key, co = column, "null::text"
                name = "max(p.proveedor)" if by == BY_SUPPLIER else "null::text"
                join = f"left join {self.schema}.productos p on p.producto_key = item.producto_key"
            segments = ",\n".join(
                f"sum(item.seg_{segment}) as seg_{segment}" for segment in SEGMENTS
            )
            query = f"""{base}
select {key} as key, {co} as co, {name} as name, {segments},
       sum(item.value) as value, sum(item.cost) as cost,
       count(*) filter (where item.value > 0) as with_stock,
       count(*) filter (where {status[STATUS_OUT_OF_STOCK]}) as out_of_stock,
       count(*) filter (where {status[STATUS_OVERSTOCK]}) as overstock,
       coalesce(sum(item.value) filter (where {status[STATUS_OVERSTOCK]}), 0) as overstock_value,
       count(*) filter (where {status[STATUS_NO_SALES]}) as no_sales,
       coalesce(sum(item.value) filter (where {status[STATUS_NO_SALES]}), 0) as no_sales_value
from item {join}
where item.value <> 0 or item.cost <> 0
group by 1, 2"""
            rows = await self._fetch(query, *params.values)
            centers = await self._names() if by == BY_CO else {}
            stores = await self._warehouses() if by_warehouse else {}
            totals = []
            for row in rows:
                code = _text(row["key"])
                segment = None
                label = _text(row["name"])
                if by == BY_CO:
                    label = centers.get(code or "", code)
                elif by_warehouse:
                    store = stores.get(code or "")
                    label = store.name if store else code
                    segment = store.segment if store else None
                elif label is None:
                    label = code
                totals.append(
                    GroupTotals(
                        key=code,
                        name=label,
                        co=_text(row["co"]),
                        segment=segment,
                        stock_by_segment=_segments(row),
                        stock=_decimal(row["value"]),
                        cost=_decimal(row["cost"]),
                        references_with_stock=int(row["with_stock"] or 0),
                        out_of_stock=int(row["out_of_stock"] or 0),
                        overstock=int(row["overstock"] or 0),
                        overstock_value=_decimal(row["overstock_value"]),
                        no_sales=int(row["no_sales"] or 0),
                        no_sales_value=_decimal(row["no_sales_value"]),
                    )
                )
            return totals

        return await self._cached(("groups", filters, window, by), load)

    async def items(
        self,
        filters: InventoryFilters,
        window: Window,
        *,
        by_warehouse: bool,
        status: str | None,
        search: str | None,
        sort: str,
        descending: bool,
        offset: int,
        limit: int,
    ) -> ItemPage:
        """A page of references, one per operation center (or warehouse) they are in."""

        async def load():
            params = _Params()
            base = self._items_sql(filters, window, params, by_warehouse)
            days = params.add(window.days(filters.basis))
            threshold = params.add(filters.overstock_days)
            conditions = self._conditions(days, threshold)
            where = ["(item.value <> 0 or item.cost <> 0)"]
            if status == STATUS_NORMAL:
                where.append(" and ".join(f"not ({cond})" for cond in conditions.values()))
            elif status is not None:
                where.append(conditions[status])
            if search is not None:
                term = params.add(_like(search))
                where.append(f"(p.sku ilike {term} or p.descripcion ilike {term})")
            direction = "desc" if descending else "asc"
            order = _ITEM_SORTS[sort]
            cases = "\n".join(
                f"         when {cond} then '{name}'" for name, cond in conditions.items()
            )
            query = f"""{base}
select item.*, p.sku, p.descripcion, p.cod_proveedor, p.proveedor, p.categoria,
       p.subcategoria, p.linea, p.fabricante,
       case when item.cost > 0 then greatest(item.value, 0) * {days} / item.cost end as days,
       case
{cases}
         else '{STATUS_NORMAL}' end as status,
       count(*) over () as total
from item
left join {self.schema}.productos p on p.producto_key = item.producto_key
where {" and ".join(where)}
order by {order} {direction} nulls last, item.co, item.bodega, p.sku
limit {params.add(limit)} offset {params.add(offset)}"""
            rows = await self._fetch(query, *params.values)
            items = [
                ItemRow(
                    co=_text(row["co"]) or "",
                    warehouse=_text(row["bodega"]),
                    sku=_text(row["sku"]),
                    description=_text(row["descripcion"]),
                    supplier_code=_text(row["cod_proveedor"]),
                    supplier=_text(row["proveedor"]),
                    category=_text(row["categoria"]),
                    subcategory=_text(row["subcategoria"]),
                    line=_text(row["linea"]),
                    manufacturer=_text(row["fabricante"]),
                    stock=_decimal(row["value"]),
                    qty=_decimal(row["qty"]),
                    stock_by_segment=_segments(row),
                    cost=_decimal(row["cost"]),
                    qty_sold=_decimal(row["qty_sold"]),
                    days=None if row["days"] is None else _decimal(row["days"]),
                    status=str(row["status"]),
                    last_sale=row["last_sale"] if isinstance(row["last_sale"], date) else None,
                )
                for row in rows
            ]
            total = int(rows[0]["total"]) if rows else 0
            if not rows and offset:
                first = await self.items(
                    filters,
                    window,
                    by_warehouse=by_warehouse,
                    status=status,
                    search=search,
                    sort="value",
                    descending=True,
                    offset=0,
                    limit=1,
                )
                total = first.total
            return ItemPage(items, total)

        key = (
            "items",
            filters,
            window,
            by_warehouse,
            status,
            search,
            sort,
            descending,
            offset,
            limit,
        )
        return await self._cached(key, load)

    async def _names(self) -> dict[str, str]:
        async def load():
            rows = await self._fetch(
                f"select codigo, descripcion from {self.schema}.centros_operacion"
            )
            return {
                str(row["codigo"]).strip(): _text(row["descripcion"]) or str(row["codigo"])
                for row in rows
                if row["codigo"] is not None
            }

        return await self._cached(("names",), load)

    async def _warehouses(self) -> dict[str, Warehouse]:
        """Every warehouse by code, with its segment (inactive ones too, for old stock)."""

        async def load():
            rows = await self._fetch(
                f"""select b.codigo, b.descripcion, b.co, b.estado, {_WAREHOUSE_SEGMENT} as segment,
       exists (select 1 from {self.schema}.inventario_fecha i
               where i.bodega_key = b.bodega_key and i.existencia <> 0) as has_stock
from {self.schema}.bodegas b"""
            )
            return {
                str(row["codigo"]).strip(): Warehouse(
                    code=str(row["codigo"]).strip(),
                    name=_text(row["descripcion"]) or str(row["codigo"]).strip(),
                    co=_text(row["co"]),
                    segment=str(row["segment"]),
                    has_stock=bool(row["has_stock"]),
                    active=_text(row["estado"]) == "Activo",
                )
                for row in rows
                if row["codigo"] is not None
            }

        return await self._cached(("warehouses",), load)

    async def options(self) -> Options:
        """The values the filters offer."""

        async def load():
            schema = self.schema
            centers = await self._fetch(
                f"select codigo, descripcion from {schema}.centros_operacion "
                "where estado = 'A' order by codigo"
            )
            groups = await self._fetch(
                f"select distinct categoria, subcategoria, linea from {schema}.productos "
                "where categoria is not null order by 1, 2 nulls first, 3 nulls first"
            )
            makers = await self._fetch(
                f"select distinct fabricante from {schema}.productos "
                "where fabricante is not null order by 1"
            )
            channels = await self._fetch(
                f"select distinct canal from {schema}.clientes where canal is not null order by 1"
            )
            stores = await self._warehouses()
            return Options(
                centers=[
                    (str(row["codigo"]).strip(), _text(row["descripcion"]) or "") for row in centers
                ],
                groups=[
                    ProductGroup(
                        str(row["categoria"]).strip(),
                        _text(row["subcategoria"]),
                        _text(row["linea"]),
                    )
                    for row in groups
                ],
                manufacturers=[str(row["fabricante"]).strip() for row in makers],
                channels=[str(row["canal"]).strip() for row in channels],
                warehouses=sorted(
                    (store for store in stores.values() if store.active or store.has_stock),
                    key=lambda store: (store.co or "", SEGMENTS.index(store.segment), store.code),
                ),
            )

        return await self._cached(("options",), load)

    async def stock_taken_at(self) -> datetime | None:
        """When the stock photo was taken."""

        async def load():
            rows = await self._fetch(
                f"select max(foto_at) as taken from {self.schema}.inventario_fecha"
            )
            taken = rows[0]["taken"] if rows else None
            return taken if isinstance(taken, datetime) else None

        return await self._cached(("taken",), load)


__all__ = ["DISCOUNT_SKU", "WarehouseStockSource"]
