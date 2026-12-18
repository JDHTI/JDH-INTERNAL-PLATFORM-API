"""The sales frequency of each product in each C.O., read from the warehouse (2026-12-18).

- ``consumo.ventas``: the invoiced lines (returns already negative). A month counts as a
  month with sales when its net units are above zero. The C.O. is the document's (``co``),
  the same the sales orders carry; on November 2026 it differed from the dispatching
  warehouse's in 754 of 179,356 lines.
- The commercial-discount article ``NC530535`` is not a sale; lines without reference are left
  out.
- ``consumo.productos.descripcion_corta``: the short description, for the «TALLER» rule.

On 2026-12-18 the four months August to November 2026 gave about 14,500 products by C.O.
(7,223 with sales every month) and read within a few seconds.
"""

from __future__ import annotations

import re
from datetime import date

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.service_level.domain.automatic import SalesFrequency

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DISCOUNT_SKU = "NC530535"

_QUERY = """
with monthly as (
  select btrim(v.co) as co, btrim(v.sku) as sku, date_trunc('month', v.fecha) as month,
         sum(v.cantidad) as qty
  from {schema}.ventas v
  where v.fecha between $1 and $2
    and v.sku is not null and v.co is not null
    and btrim(v.sku) is distinct from $3
  group by 1, 2, 3),
products as (
  select btrim(sku) as sku, max(descripcion_corta) as short_description
  from {schema}.productos
  where sku is not null
  group by 1)
select m.co, m.sku, count(*) filter (where m.qty > 0) as months, p.short_description
from monthly m
left join products p on p.sku = m.sku
group by m.co, m.sku, p.short_description
"""


class WarehouseSalesFrequency:
    """The months with sales of each product by C.O., from ``consumo``."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 120.0
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds for the query.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError(f"Invalid identifier: {schema}")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout

    async def frequencies(self, since: date, until: date) -> list[SalesFrequency]:
        """Each product with sales lines in a C.O. in the days.

        Raises:
            DependencyUnavailableError: The warehouse did not answer.
        """

        try:
            rows = await self.connection.fetch(
                _QUERY.format(schema=self.schema),
                since,
                until,
                DISCOUNT_SKU,
                timeout=self.timeout,
                settings={"jit": "off"},
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudieron leer las ventas del DWH; intenta de nuevo en un momento"
            ) from exc
        return [
            SalesFrequency(
                co=str(row["co"]),
                sku=str(row["sku"]),
                months_with_sales=int(row["months"] or 0),
                short_description=row["short_description"],
            )
            for row in rows
            if row["co"] and row["sku"]
        ]


__all__ = ["DISCOUNT_SKU", "WarehouseSalesFrequency"]
