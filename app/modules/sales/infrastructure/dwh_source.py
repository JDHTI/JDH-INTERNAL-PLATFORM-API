"""The sales of the warehouse summed for the copy of Ventas y márgenes.

``consumo.ventas`` by day, dispatching warehouse, reference, the customer's current channel
(``consumo.clientes.canal``) and the commercial-discount flag. Measured on 2026-12-07: a month is
96 000-108 000 rows read in 7-12 s; April 2026 sums $29 080.2 M with the discounts, $29 274.6 M
without and $24 217.0 M of cost, as the area's board and UnoEE.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.inventory.domain.entities import (
    SEGMENT_BP,
    SEGMENT_BSP,
    SEGMENT_OTHER,
    SEGMENT_PROMOTIONAL,
)
from app.modules.sales.domain.entities import DISCOUNT_SKU, ZERO, DailySale, SalesWarehouse
from app.modules.supplier_service_level.domain.entities import normalize_co

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TAG = "/* plataforma:ventas-margenes */"

_DAILY = """
select v.fecha, coalesce(v.cod_bodega, '') as bodega, coalesce(b.co, v.co) as co,
       coalesce(v.producto_key, '') as producto_key, coalesce(c.canal, '') as canal,
       coalesce(v.sku, '') = $3 as descuento,
       sum(v.subtotal) as venta, sum(v.costo) as costo, sum(v.cantidad) as cantidad,
       count(*) as lineas
from {schema}.ventas v
left join {schema}.bodegas b on b.codigo = v.cod_bodega
left join {schema}.clientes c on c.cliente_key = v.cliente_key
where v.fecha between $1 and $2
group by 1, 2, 3, 4, 5, 6
"""

_WAREHOUSES = f"""
select b.codigo, b.descripcion, b.co,
       case when b.clasificacion_bodega = 'BP' then '{SEGMENT_BP}'
            when b.clasificacion_bodega = 'BSP' then '{SEGMENT_BSP}'
            when b.promocional = 'Si' then '{SEGMENT_PROMOTIONAL}'
            else '{SEGMENT_OTHER}' end as segment
from {{schema}}.bodegas b
"""


def _decimal(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def daily_from_row(row: Mapping) -> DailySale:
    return DailySale(
        day=row["fecha"],
        co=normalize_co(row["co"]) or "",
        warehouse=str(row["bodega"] or "").strip(),
        product_key=str(row["producto_key"] or ""),
        channel=str(row["canal"] or "").strip(),
        discount=bool(row["descuento"]),
        sales=_decimal(row["venta"]),
        cost=_decimal(row["costo"]),
        qty=_decimal(row["cantidad"]),
        lines=int(row["lineas"] or 0),
    )


class WarehouseSalesSource:
    """The sales and the warehouses, from ``consumo``."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 300.0
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds per query (a month reads in 7-12 s, longer cold).

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError(f"Invalid identifier: {schema}")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout

    async def _fetch(self, query: str, *args):
        try:
            return await self.connection.fetch(
                f"{_TAG}\n{query}", *args, timeout=self.timeout, settings={"jit": "off"}
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudieron leer las ventas del DWH; intenta de nuevo en un momento"
            ) from exc

    async def daily(self, since: date, until: date) -> list[DailySale]:
        rows = await self._fetch(_DAILY.format(schema=self.schema), since, until, DISCOUNT_SKU)
        return [daily_from_row(row) for row in rows]

    async def warehouses(self) -> list[SalesWarehouse]:
        rows = await self._fetch(_WAREHOUSES.format(schema=self.schema))
        return [
            SalesWarehouse(
                code=str(row["codigo"]).strip(),
                name=str(row["descripcion"] or row["codigo"]).strip(),
                co=normalize_co(row["co"]),
                segment=str(row["segment"]),
            )
            for row in rows
            if row["codigo"] is not None
        ]

    async def centers(self) -> list[tuple[str, str]]:
        rows = await self._fetch(f"select codigo, descripcion from {self.schema}.centros_operacion")
        return [
            (normalize_co(row["codigo"]) or "", str(row["descripcion"] or row["codigo"]).strip())
            for row in rows
            if row["codigo"] is not None
        ]


__all__ = ["WarehouseSalesSource", "daily_from_row"]
