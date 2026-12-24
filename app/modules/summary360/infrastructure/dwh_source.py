"""The reads of Resumen 360 that no other view makes, live from the warehouse.

- ``consumo.inventario_corte``: one cut a month, the open month at today (a year in 0.4 s).
- ``consumo.cuentas_por_pagar``: the balance at a day goes over every movement up to it (11 M
  rows, about 13 s on 2026-12-24), so it is kept for hours: it changes once a day.
- ``consumo.entradas_compras``: the purchases with VAT of the period, for the days of payment.

Answers are kept and a read in flight is shared; a read is not cancelled with the request that
started it, so a request that gave up leaves the cache filled for the retry.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.summary360.domain.entities import (
    PAYABLE_ACCOUNTS,
    UNSELLABLE_PATTERN,
    ZERO,
    Payables,
    StockClose,
    SummaryFilters,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TAG = "/* plataforma:resumen-360 */"


def _decimal(value: object) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _retrieve(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


class WarehouseSummary360Source:
    """The stock cuts, the payables and the purchases with VAT, over ``consumo``."""

    def __init__(
        self,
        connection: DataProviderConnection,
        schema: str = "consumo",
        timeout: float = 25.0,
        cache_seconds: float = 600.0,
        payables_cache_seconds: float = 21600.0,
        max_concurrent: int = 2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query (the proxy cuts at 30 s).
            cache_seconds (float): Seconds the stock and the purchases are kept.
            payables_cache_seconds (float): Seconds a balance of the payables is kept.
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
        self.payables_cache_seconds = payables_cache_seconds
        self._gate = asyncio.Semaphore(max(1, max_concurrent))
        self._clock = clock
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
                    "No se pudo leer el resumen del DWH; intenta de nuevo en un momento"
                ) from exc

    async def _cached(self, key: tuple, load: Callable[[], Awaitable[Any]], seconds: float) -> Any:
        found = self._cache.get(key)
        if found is not None and found[0] > self._clock():
            return found[1]
        task = self._loading.get(key)
        if task is None:
            task = asyncio.ensure_future(self._load(key, load, seconds))
            task.add_done_callback(_retrieve)
            self._loading[key] = task
        return await asyncio.shield(task)

    async def _load(self, key: tuple, load: Callable[[], Awaitable[Any]], seconds: float) -> Any:
        try:
            value = await load()
            now = self._clock()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            self._cache[key] = (now + seconds, value)
            return value
        finally:
            self._loading.pop(key, None)

    async def closes(self, filters: SummaryFilters, since: date, until: date) -> list[StockClose]:
        async def load():
            values: list[Any] = [since, until]
            where = ["c.fecha_corte between $1 and $2"]
            for column, value in (
                ("c.co_bodega", filters.co),
                ("p.categoria", filters.category),
                ("p.subcategoria", filters.subcategory),
                ("p.linea", filters.line),
                ("p.fabricante", filters.manufacturer),
                ("p.cod_proveedor", filters.supplier),
            ):
                if value is not None:
                    values.append(value)
                    where.append(f"{column} = ${len(values)}")
            values.append(UNSELLABLE_PATTERN)
            pattern = f"${len(values)}"
            query = f"""
select c.fecha_corte as cutoff,
       coalesce(sum(c.costo_prom_total), 0) as total,
       coalesce(sum(c.costo_prom_total) filter (
         where coalesce(b.promocional, 'No') <> 'Si'
           and coalesce(b.descripcion, '') !~* {pattern}
       ), 0) as sellable
from {self.schema}.inventario_corte c
left join {self.schema}.bodegas b on b.bodega_key = c.bodega_key
left join {self.schema}.productos p on p.producto_key = c.producto_key
where {" and ".join(where)}
group by c.fecha_corte"""
            last: dict[date, StockClose] = {}
            for row in await self._fetch(query, *values):
                cutoff = row["cutoff"]
                if not isinstance(cutoff, date):
                    continue
                month = cutoff.replace(day=1)
                found = last.get(month)
                if found is None or cutoff > found.cutoff:
                    last[month] = StockClose(
                        month, cutoff, _decimal(row["total"]), _decimal(row["sellable"])
                    )
            return [last[month] for month in sorted(last)]

        return await self._cached(("closes", filters, since, until), load, self.cache_seconds)

    async def payables(self, cutoff: date) -> Payables:
        async def load():
            # Grouped by account the warehouse joins by hash (13 s); a filter on the accounts
            # alone turns into a nested loop that does not finish.
            rows = await self._fetch(
                f"""
select left(auxiliar, 4) as account, -sum(neto) as balance
from {self.schema}.cuentas_por_pagar
where fecha_movimiento <= $1
group by 1""",
                cutoff,
            )
            value = sum(
                (_decimal(row["balance"]) for row in rows if row["account"] in PAYABLE_ACCOUNTS),
                ZERO,
            )
            return Payables(cutoff, value)

        return await self._cached(("payables", cutoff), load, self.payables_cache_seconds)

    async def purchases_with_tax(self, since: date, until: date) -> Decimal:
        async def load():
            rows = await self._fetch(
                f"""
select coalesce(sum(valor_neto_local), 0) as value
from {self.schema}.entradas_compras
where fecha between $1 and $2
  and (documento like 'EA-%' or documento like 'DE-%'
       or (documento like 'EAI-%' and upper(referencia) not like 'SERVICIO%'))""",
                since,
                until,
            )
            return _decimal(rows[0]["value"]) if rows else ZERO

        return await self._cached(("purchases", since, until), load, self.cache_seconds)


__all__ = ["WarehouseSummary360Source"]
