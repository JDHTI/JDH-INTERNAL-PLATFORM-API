"""The pending purchase orders and the purchase entries, read live from the warehouse.

- ``consumo.ordenes_compra_pendientes``: the approved or partial purchase order lines with
  quantity pending (5 355 on 2026-12-07, read whole in 0.8 s).
- ``consumo.entradas_compras``: the entries (``EA-``) and returns (``DE-``), voided ones out,
  since 2010. A year by month and supplier reads in 0.4 s.
- ``consumo.productos`` for the reference, its commercial supplier and groups.

Answers are kept ``cache_seconds`` and at most two queries run at once.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.purchases.domain.entities import (
    BY_CATEGORY,
    BY_CO,
    BY_LINE,
    BY_MANUFACTURER,
    BY_MONTH,
    BY_NIT,
    BY_SUBCATEGORY,
    BY_SUPPLIER,
    BY_WAREHOUSE,
    ZERO,
    EntryGroup,
    EntryLead,
    PendingLine,
    Product,
    PurchaseFilters,
)
from app.modules.supplier_service_level.domain.entities import normalize_co, normalize_nit

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TAG = "/* plataforma:compras */"
_NIT = r"regexp_replace(split_part(e.nit_proveedor_documento, '-', 1), '\D', '', 'g')"

# What each breakdown of the entries groups by, and the name it shows.
_ENTRY_KEYS = {
    BY_MONTH: ("to_char(e.fecha, 'YYYY-MM')", "null::text"),
    BY_SUPPLIER: ("p.cod_proveedor", "max(p.proveedor)"),
    BY_NIT: (_NIT, "max(e.razon_social_proveedor_documento)"),
    BY_CO: ("e.co_docto", "null::text"),
    BY_WAREHOUSE: ("e.bodega", "null::text"),
    BY_CATEGORY: ("p.categoria", "null::text"),
    BY_SUBCATEGORY: ("p.subcategoria", "null::text"),
    BY_LINE: ("p.linea", "null::text"),
    BY_MANUFACTURER: ("p.fabricante", "null::text"),
}

_PENDING = """
select o.estado, o.nro_orden, o.co_docto, o.bodega, o.referencia, o.cant_ordenada,
       o.cant_entrada, o.cant_pendiente, o.fecha_orden, o.valor_neto, o.valor_impuestos,
       o.valor_neto_pendiente, o.nit_proveedor_orden, o.razon_social_proveedor_orden,
       o.dias_desde_orden, p.sku, p.descripcion, p.cod_proveedor, p.proveedor, p.categoria,
       p.subcategoria, p.linea, p.fabricante
from {schema}.ordenes_compra_pendientes o
left join {schema}.productos p on p.producto_key = o.producto_key
"""

_LEADS = """
select e.co_docto, e.bodega, e.docto_orden, e.referencia, e.nit_proveedor_documento,
       e.fecha - e.fecha_documento_oc as days, p.sku, p.descripcion, p.cod_proveedor,
       p.proveedor, p.categoria, p.subcategoria, p.linea, p.fabricante
from {schema}.entradas_compras e
left join {schema}.productos p on p.producto_key = e.producto_key
where e.fecha between $1 and $2 and e.documento like 'EA-%' and e.fecha_documento_oc is not null
"""

_MEASURES = """
       coalesce(sum(e.valor_subtotal_local) filter (where e.documento like 'EA-%'), 0) as entries,
       -coalesce(sum(e.valor_subtotal_local) filter (where e.documento like 'DE-%'), 0) as returns,
       coalesce(sum(e.valor_subtotal_local), 0) as net,
       count(distinct e.documento) filter (where e.documento like 'EA-%') as documents,
       count(distinct e.docto_orden) filter (where e.documento like 'EA-%') as orders,
       count(distinct e.referencia) as refs,
       count(distinct p.cod_proveedor) as suppliers,
       avg(e.fecha - e.fecha_documento_oc)
         filter (where e.documento like 'EA-%' and e.fecha_documento_oc is not null) as lead"""


def _decimal(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _product(row: Mapping) -> Product:
    return Product(
        sku=_text(row["sku"]) or _text(row["referencia"]),
        description=_text(row["descripcion"]),
        supplier_code=_text(row["cod_proveedor"]),
        supplier=_text(row["proveedor"]),
        category=_text(row["categoria"]),
        subcategory=_text(row["subcategoria"]),
        line=_text(row["linea"]),
        manufacturer=_text(row["fabricante"]),
    )


def pending_from_row(row: Mapping) -> PendingLine:
    """A pending line, its value before VAT in proportion to what is still to arrive."""

    ordered = _decimal(row["cant_ordenada"])
    pending = max(_decimal(row["cant_pendiente"]), ZERO)
    before_tax = _decimal(row["valor_neto"]) - _decimal(row["valor_impuestos"])
    value = before_tax * pending / ordered if ordered > ZERO else before_tax
    return PendingLine(
        document=_text(row["nro_orden"]) or "",
        status=_text(row["estado"]),
        co=normalize_co(row["co_docto"]) or "",
        warehouse=_text(row["bodega"]),
        product=_product(row),
        nit=normalize_nit(row["nit_proveedor_orden"]),
        nit_name=_text(row["razon_social_proveedor_orden"]),
        order_date=row["fecha_orden"] if isinstance(row["fecha_orden"], date) else None,
        days=max(int(row["dias_desde_orden"] or 0), 0),
        qty_ordered=ordered,
        qty_received=_decimal(row["cant_entrada"]),
        qty_pending=pending,
        value=value,
        value_with_tax=_decimal(row["valor_neto_pendiente"]),
    )


def lead_from_row(row: Mapping) -> EntryLead:
    return EntryLead(
        co=normalize_co(row["co_docto"]) or "",
        warehouse=_text(row["bodega"]),
        document=_text(row["docto_orden"]),
        product=_product(row),
        nit=normalize_nit(row["nit_proveedor_documento"]),
        days=int(row["days"] or 0),
    )


def _group_from_row(row: Mapping) -> EntryGroup:
    lead = row["lead"]
    key = _text(row["key"])
    return EntryGroup(
        key=key,
        name=_text(row["name"]) or key,
        entries=_decimal(row["entries"]),
        returns=_decimal(row["returns"]),
        net=_decimal(row["net"]),
        documents=int(row["documents"] or 0),
        orders=int(row["orders"] or 0),
        references=int(row["refs"] or 0),
        suppliers=int(row["suppliers"] or 0),
        real_lead_days=None if lead is None else _decimal(lead),
    )


class WarehousePurchaseReportSource:
    """The purchases queries of the «Ventas e inventarios» views, over ``consumo``."""

    def __init__(
        self,
        connection: DataProviderConnection,
        schema: str = "consumo",
        timeout: float = 25.0,
        cache_seconds: float = 600.0,
        max_concurrent: int = 2,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query (the proxy cuts at 30 s).
            cache_seconds (float): Seconds an answer is kept.
            max_concurrent (int): Queries at once.
            clock (Callable[[], float]): Monotonic seconds, for tests.
            now (Callable[[], datetime]): The time a photo is read at.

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
        self._now = now
        self._cache: dict[tuple, tuple[float, Any]] = {}

    async def _fetch(self, query: str, *args):
        async with self._gate:
            try:
                return await self.connection.fetch(
                    f"{_TAG}\n{query}", *args, timeout=self.timeout, settings={"jit": "off"}
                )
            except DataProviderUnavailable as exc:
                raise DependencyUnavailableError(
                    "No se pudieron leer las compras del DWH; intenta de nuevo en un momento"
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

    async def pending_lines(self) -> tuple[list[PendingLine], datetime]:
        async def load():
            rows = await self._fetch(_PENDING.format(schema=self.schema))
            return [pending_from_row(row) for row in rows], self._now()

        lines, read_at = await self._cached(("pending",), load)
        return list(lines), read_at

    async def recent_leads(self, since: date, until: date) -> list[EntryLead]:
        async def load():
            rows = await self._fetch(_LEADS.format(schema=self.schema), since, until)
            return [lead_from_row(row) for row in rows]

        return await self._cached(("leads", since, until), load)

    def _entries_where(
        self, filters: PurchaseFilters, since: date, until: date
    ) -> tuple[str, list[Any]]:
        values: list[Any] = [since, until]
        where = [
            "e.fecha between $1 and $2",
            "(e.documento like 'EA-%' or e.documento like 'DE-%')",
        ]
        for column, value in (
            ("e.co_docto", filters.co),
            ("p.categoria", filters.category),
            ("p.subcategoria", filters.subcategory),
            ("p.linea", filters.line),
            ("p.fabricante", filters.manufacturer),
            ("p.cod_proveedor", filters.supplier),
            (_NIT, filters.nit),
            ("e.bodega", filters.warehouse),
            ("e.docto_orden", filters.document),
        ):
            if value is not None:
                values.append(value)
                where.append(f"{column} = ${len(values)}")
        return " and ".join(where), values

    async def entry_groups(
        self, filters: PurchaseFilters, since: date, until: date, by: str
    ) -> list[EntryGroup]:
        async def load():
            key, name = _ENTRY_KEYS[by]
            where, values = self._entries_where(filters, since, until)
            query = f"""
select {key} as key, {name} as name, {_MEASURES}
from {self.schema}.entradas_compras e
left join {self.schema}.productos p on p.producto_key = e.producto_key
where {where}
group by 1"""
            return [_group_from_row(row) for row in await self._fetch(query, *values)]

        return await self._cached(("entries", filters, since, until, by), load)

    async def entry_totals(self, filters: PurchaseFilters, since: date, until: date) -> EntryGroup:
        async def load():
            where, values = self._entries_where(filters, since, until)
            query = f"""
select null::text as key, 'Total' as name, {_MEASURES}
from {self.schema}.entradas_compras e
left join {self.schema}.productos p on p.producto_key = e.producto_key
where {where}"""
            rows = await self._fetch(query, *values)
            return _group_from_row(rows[0])

        return await self._cached(("entry_totals", filters, since, until), load)

    async def entries_until(self) -> date | None:
        async def load():
            rows = await self._fetch(
                f"select max(fecha) as last from {self.schema}.entradas_compras "
                "where fecha <= current_date"
            )
            last = rows[0]["last"] if rows else None
            return last if isinstance(last, date) else None

        return await self._cached(("until",), load)

    async def labels(self, by: str) -> Mapping[str, str]:
        """The names of the operation centers or the warehouses; nothing for the rest."""

        tables = {BY_CO: "centros_operacion", BY_WAREHOUSE: "bodegas"}
        if by not in tables:
            return {}

        async def load():
            rows = await self._fetch(f"select codigo, descripcion from {self.schema}.{tables[by]}")
            return {
                str(row["codigo"]).strip(): _text(row["descripcion"]) or str(row["codigo"])
                for row in rows
                if row["codigo"] is not None
            }

        return await self._cached(("labels", by), load)


__all__ = [
    "WarehousePurchaseReportSource",
    "lead_from_row",
    "pending_from_row",
]
