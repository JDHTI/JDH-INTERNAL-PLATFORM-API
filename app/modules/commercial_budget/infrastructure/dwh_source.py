"""A month of sales by customer branch and the rep master, read from the warehouse.

Checked against BI's workbook (PLANTILLA PRESUPUESTO, September 2026) on 2026-11-26: the
monthly totals of 2025-09, 2026-06 and 2026-08 match to the peso.

- Sale = ``sum(subtotal)`` of every line except the commercial discounts SKU ``NC530535``,
  compared null-safe: the 2025 rows of C.O. 100 have no SKU and are sales. No filter on
  ``concepto`` or ``estado`` (returns subtract; those old rows are not 'Comprometida').
- One month per query on the ``fecha`` index takes 2–6 s cold and about 1 s warm.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.commercial_budget.domain.entities import (
    COLLECTION_ACCOUNTS,
    COLLECTION_DOCUMENTS,
    CustomerCollection,
    SaleLine,
    SalesRep,
)
from app.modules.supplier_service_level.domain.entities import normalize_co

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SETTINGS = {"jit": "off"}

# By customer branch, reference and operation center since Seguimiento de ventas (2026-12-21);
# the budget's sales by customer are the sum of these rows. The C.O. is the dispatching
# warehouse's, else the invoice's, as in Ventas y márgenes. November 2026: 179,356 lines in
# 108,427 rows, 1.4 s.
_MONTH = """
select coalesce(nullif(btrim(v.cliente_key::text), ''), '-1') as cliente_key,
       coalesce(btrim(v.sku), '') as sku, coalesce(b.co, v.co) as co,
       sum(v.subtotal) as net, sum(v.costo) as cost, sum(v.cantidad) as quantity,
       count(*) as lines
from {schema}.ventas v
left join {schema}.bodegas b on b.codigo = v.cod_bodega
where v.fecha >= $1 and v.fecha < $2
  and btrim(v.sku) is distinct from 'NC530535'
group by 1, 2, 3
"""

# Collection by customer branch (2026-12-23): credits less debits of the customers' accounts by
# RC, RCI and NCC not voided, by the document's date. November 2026: $33,077 M, against the
# $34,466 M of every receipt's received value, the rule before (``consumo.recaudos``, which has
# neither the account nor the RCI and NCC).
_COLLECTION = """
select coalesce(nullif(btrim(r.cliente_key::text), ''), '-1') as cliente_key,
       sum(r.valor_credito - r.valor_debito) as amount,
       count(distinct (r.co_docto, r.tipo_docto, r.documento)) as receipts
from {schema}.recaudos_cuentas r
where r.fecha_docto >= $1 and r.fecha_docto < $2
  and r.cuenta = any($3::text[]) and r.tipo_docto = any($4::text[])
  and not r.anulado
group by 1
"""

_REPS = """
select btrim(v.codigo::text) as codigo, v.nombre, v.estado, v.equipo, v.clase_equipo,
       v.regional, v.unidad_negocio
from {schema}.vendedores v
where coalesce(btrim(v.codigo::text), '') <> ''
"""


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _added(first: SaleLine, second: SaleLine) -> SaleLine:
    return replace(
        first,
        net=first.net + second.net,
        cost=first.cost + second.cost,
        quantity=first.quantity + second.quantity,
        lines=first.lines + second.lines,
    )


def _sale_lines(rows) -> list[SaleLine]:
    found: dict[tuple[str, str, str], SaleLine] = {}
    for row in rows:
        line = SaleLine(
            customer_key=str(row["cliente_key"]),
            sku=str(row["sku"] or ""),
            co=normalize_co(row["co"]) or "",
            net=Decimal(str(row["net"] or 0)),
            cost=Decimal(str(row["cost"] or 0)),
            quantity=Decimal(str(row["quantity"] or 0)),
            lines=int(row["lines"] or 0),
        )
        key = (line.customer_key, line.sku, line.co)
        other = found.get(key)
        # «1» and «001» are the same operation center.
        found[key] = line if other is None else _added(other, line)
    return list(found.values())


class WarehouseBudgetSource:
    """Sales and reps from ``consumo``."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 300.0
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError(f"Invalid schema: {schema}")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout

    async def _fetch(self, query: str, *args):
        try:
            return await self.connection.fetch(
                query.format(schema=self.schema), *args, timeout=self.timeout, settings=_SETTINGS
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudieron leer las ventas del DWH; intenta de nuevo en un momento"
            ) from exc

    async def month_lines(self, start: date, following: date) -> list[SaleLine]:
        """The month's sales by customer branch, reference and operation center."""

        rows = await self._fetch(_MONTH, start, following)
        # About 110,000 rows: off the event loop, so the API goes on answering.
        return await asyncio.to_thread(_sale_lines, rows)

    async def collection(self, start: date, following: date) -> list[CustomerCollection]:
        """Every customer branch's collection of the month."""

        rows = await self._fetch(
            _COLLECTION, start, following, list(COLLECTION_ACCOUNTS), list(COLLECTION_DOCUMENTS)
        )
        return [
            CustomerCollection(
                customer_key=str(row["cliente_key"]),
                amount=Decimal(str(row["amount"] or 0)),
                receipts=int(row["receipts"] or 0),
            )
            for row in rows
        ]

    async def reps(self) -> list[SalesRep]:
        """The rep master: team, class, regional and business unit of each rep."""

        rows = await self._fetch(_REPS)
        return [
            SalesRep(
                code=row["codigo"],
                name=_text(row["nombre"]),
                team=_text(row["equipo"]),
                team_class=_text(row["clase_equipo"]),
                regional=_text(row["regional"]),
                business_unit=_text(row["unidad_negocio"]),
                is_active=_text(row["estado"]) == "A",
            )
            for row in rows
        ]


__all__ = ["WarehouseBudgetSource"]
