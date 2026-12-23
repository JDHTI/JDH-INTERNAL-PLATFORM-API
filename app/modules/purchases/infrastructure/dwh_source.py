"""The pending purchase orders and the purchase entries, read live from the warehouse.

- ``consumo.ordenes_compra_pendientes``: the approved or partial purchase order lines with
  quantity pending (5 355 on 2026-12-07, read whole in 0.8 s).
- ``consumo.entradas_compras``: the entries (``EA-``) and returns (``DE-``), voided ones out,
  since 2010. A year by supplier with its total reads in about 2.5 s (2026-12-21).
- ``consumo.productos`` for the reference, its commercial supplier and groups.

Answers are kept ``cache_seconds`` (the entries ``entries_cache_seconds``) and at most two
queries run at once. A read in flight is shared and is not cancelled with the request that
started it: when the request gives up, the read still fills the cache for the retry.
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
    BY_ORIGIN,
    BY_REASON,
    BY_SUBCATEGORY,
    BY_SUPPLIER,
    BY_WAREHOUSE,
    ORIGIN_IMPORT,
    ORIGIN_IMPORT_COSTS,
    ORIGIN_LABELS,
    ORIGIN_NATIONAL,
    ORIGIN_SURCHARGES,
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
# The last day with entries is looked for in these days first (the date index), then in all.
_RECENT_DAYS = 120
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
    BY_ORIGIN: ("e.origen", "null::text"),
    BY_REASON: ("e.desc_motivo", "null::text"),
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

# The origin of an entry line (2026-12-23, with dwh-agent): EA and DE are the national purchases;
# EAI, the automatic import entries, carry the imported goods on a reference and the import's
# other invoices (freight, port, customs, taxes) on SERVICIO references; SBC are the cost
# adjustments. EDI (the import's quantities, at $0) stays out.
_ORIGIN = f"""case
         when x.documento like 'EA-%' or x.documento like 'DE-%' then '{ORIGIN_NATIONAL}'
         when x.documento like 'EAI-%' and upper(x.referencia) like 'SERVICIO%'
           then '{ORIGIN_IMPORT_COSTS}'
         when x.documento like 'EAI-%' then '{ORIGIN_IMPORT}'
         when x.documento like 'SBC-%' then '{ORIGIN_SURCHARGES}'
       end"""
_COUNTED = f"e.origen in ('{ORIGIN_NATIONAL}', '{ORIGIN_IMPORT}')"
_RECEIVED = f"e.documento like 'EA-%' or e.origen = '{ORIGIN_IMPORT}'"

_MEASURES = f"""
       coalesce(sum(e.valor_subtotal_local) filter (where {_RECEIVED}), 0) as entries,
       -coalesce(sum(e.valor_subtotal_local) filter (where e.documento like 'DE-%'), 0) as returns,
       coalesce(sum(e.valor_subtotal_local) filter (where {_COUNTED}), 0) as net,
       coalesce(sum(e.valor_subtotal_local) filter (where e.origen = '{ORIGIN_IMPORT}'), 0)
         as imports,
       coalesce(sum(e.valor_subtotal_local) filter (where e.origen = '{ORIGIN_IMPORT_COSTS}'), 0)
         as import_costs,
       coalesce(sum(e.valor_subtotal_local) filter (where e.origen = '{ORIGIN_SURCHARGES}'), 0)
         as surcharges,
       count(distinct e.documento) filter (where {_RECEIVED}) as documents,
       count(distinct e.docto_orden) filter (where e.documento like 'EA-%') as orders,
       count(distinct e.referencia) filter (where {_COUNTED}) as refs,
       count(distinct p.cod_proveedor) filter (where {_COUNTED}) as suppliers,
       avg(e.fecha - e.fecha_documento_oc)
         filter (where e.documento like 'EA-%' and e.fecha_documento_oc is not null) as lead"""


def _retrieve(task: asyncio.Future[Any]) -> None:
    """Mark a finished read's error as seen: nobody may be waiting for it any more."""

    if not task.cancelled():
        task.exception()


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


def _group_from_row(row: Mapping, name: str | None = None) -> EntryGroup:
    lead = row["lead"]
    key = _text(row["key"])
    return EntryGroup(
        key=key,
        name=name or _text(row["name"]) or key,
        entries=_decimal(row["entries"]),
        returns=_decimal(row["returns"]),
        net=_decimal(row["net"]),
        documents=int(row["documents"] or 0),
        orders=int(row["orders"] or 0),
        references=int(row["refs"] or 0),
        suppliers=int(row["suppliers"] or 0),
        real_lead_days=None if lead is None else _decimal(lead),
        imports=_decimal(row["imports"]),
        import_costs=_decimal(row["import_costs"]),
        surcharges=_decimal(row["surcharges"]),
    )


class WarehousePurchaseReportSource:
    """The purchases queries of the «Ventas e inventarios» views, over ``consumo``."""

    def __init__(
        self,
        connection: DataProviderConnection,
        schema: str = "consumo",
        timeout: float = 25.0,
        cache_seconds: float = 600.0,
        entries_cache_seconds: float = 3600.0,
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
            entries_cache_seconds (float): Seconds an answer of the entries is kept.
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
        self.entries_cache_seconds = entries_cache_seconds
        self._gate = asyncio.Semaphore(max(1, max_concurrent))
        self._clock = clock
        self._now = now
        self._cache: dict[tuple, tuple[float, Any]] = {}
        self._loading: dict[tuple, asyncio.Future[Any]] = {}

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

    async def _cached(
        self, key: tuple, load: Callable[[], Awaitable[Any]], seconds: float | None = None
    ) -> Any:
        """The kept answer, or the read in flight, or a new read; cancelling the caller leaves
        the read running."""

        found = self._cache.get(key)
        if found is not None and found[0] > self._clock():
            return found[1]
        task = self._loading.get(key)
        if task is None:
            task = asyncio.ensure_future(self._load(key, load, seconds))
            task.add_done_callback(_retrieve)
            self._loading[key] = task
        return await asyncio.shield(task)

    async def _load(
        self, key: tuple, load: Callable[[], Awaitable[Any]], seconds: float | None
    ) -> Any:
        try:
            value = await load()
            now = self._clock()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            self._cache[key] = (now + (self.cache_seconds if seconds is None else seconds), value)
            return value
        finally:
            self._loading.pop(key, None)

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
        where = ["true"]
        for column, value in (
            ("e.origen", filters.origin),
            ("e.desc_motivo", filters.reason),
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

    async def entries(
        self, filters: PurchaseFilters, since: date, until: date, by: str
    ) -> tuple[list[EntryGroup], EntryGroup]:
        """The rows of a dimension and their total, in one read (``grouping sets``)."""

        async def load():
            key, name = _ENTRY_KEYS[by]
            where, values = self._entries_where(filters, since, until)
            query = f"""
select {key} as key, {name} as name, grouping({key}) = 1 as is_total, {_MEASURES}
from (
  select x.*, {_ORIGIN} as origen
  from {self.schema}.entradas_compras x
  where x.fecha between $1 and $2
    and (x.documento like 'EA-%' or x.documento like 'DE-%' or x.documento like 'EAI-%'
         or x.documento like 'SBC-%')
) e
left join {self.schema}.productos p on p.producto_key = e.producto_key
where {where}
group by grouping sets (({key}), ())"""
            rows: list[EntryGroup] = []
            total: EntryGroup | None = None
            for row in await self._fetch(query, *values):
                if row["is_total"]:
                    total = _group_from_row(row, "Total")
                else:
                    rows.append(_group_from_row(row))
            if total is None:  # the empty grouping set always answers; this is a safeguard
                total = EntryGroup(None, "Total", ZERO, ZERO, ZERO, 0, 0, 0, 0, None)
            return rows, total

        return await self._cached(
            ("entries", filters, since, until, by), load, self.entries_cache_seconds
        )

    async def entries_until(self) -> date | None:
        async def load():
            table = f"{self.schema}.entradas_compras"
            rows = await self._fetch(
                f"select max(fecha) as last from {table} "
                f"where fecha between current_date - {_RECENT_DAYS} and current_date"
            )
            last = rows[0]["last"] if rows else None
            if not isinstance(last, date):
                rows = await self._fetch(
                    f"select max(fecha) as last from {table} where fecha <= current_date"
                )
                last = rows[0]["last"] if rows else None
            return last if isinstance(last, date) else None

        return await self._cached(("until",), load, self.entries_cache_seconds)

    async def labels(self, by: str) -> Mapping[str, str]:
        """The names of the operation centers or the warehouses; nothing for the rest."""

        if by == BY_ORIGIN:
            return ORIGIN_LABELS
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
