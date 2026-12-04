"""The purchase orders and entries, read from the warehouse.

``consumo.ordenes_compra_lineas`` (DWH PR #174, 2026-12-03): one row per line (t421) of the
purchase orders «ODC» and «OCI» since 2024, without voided orders nor the lines SIESA deleted
(which the staging of t421 kept). The ``abastecimiento`` sequence builds it Mon-Sat at 04:45,
re-reading 180 days of orders:

- ``orden_compra_linea_key`` (the SIESA line), ``orden_key``, ``nro_orden`` (``ODC-64102``),
  ``tipo_documento``, ``co_docto``, ``estado_orden_codigo``, ``estado_linea_codigo`` (3
  fulfilled), ``fecha_orden``, ``fecha_cumplido`` (timestamptz, when the order was closed),
  ``fecha_entrega_esperada``, ``fecha_hora_actualizacion``.
- ``bodega``, ``referencia``, ``descripcion``, ``proveedor`` (``"cod - nombre"`` commercial),
  ``nit_proveedor_orden``, ``razon_social_proveedor_orden``.
- ``cant_ordenada``, ``cant_entrada``, ``cant_pendiente``, ``precio_unit``, ``valor_bruto``
  (price × quantity ordered) and ``docto_referencia`` (the order's «Docto. referencia»).

The area's «base» file is the lines in state 3 of the orders fulfilled in the day: 820 of 820 on
2026-12-01. The purchase entries are ``consumo.entradas_compras`` (``EA-``, «ENTRADA POR
COMPRAS», voided ones out), joined to a line by C.O., order, reference and warehouse.

Until the view exists :meth:`WarehousePurchaseSource.available` says so and the job waits.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.supplier_service_level.domain.entities import (
    DOCUMENT_TYPES,
    ZERO,
    EntrySummary,
    OrderHeader,
    PurchaseLine,
    normalize_co,
    normalize_nit,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_BOGOTA = ZoneInfo("America/Bogota")
LINE_FULFILLED = 3

_LINES = """
select l.orden_compra_linea_key, l.orden_key, l.nro_orden, l.co_docto, l.fecha_orden,
       l.fecha_cumplido, l.fecha_entrega_esperada, l.fecha_hora_actualizacion, l.bodega,
       l.referencia, l.descripcion, l.proveedor, l.nit_proveedor_orden,
       l.razon_social_proveedor_orden, l.cant_ordenada, l.cant_entrada, l.cant_pendiente,
       l.precio_unit, l.valor_bruto, l.docto_referencia
from {schema}.{view} l
where l.fecha_cumplido >= $1 and l.fecha_cumplido < $2
  and l.estado_linea_codigo = {fulfilled}
  and l.tipo_documento = any($3::text[])
"""

_ORDERS = """
select l.co_docto, l.nro_orden, min(l.fecha_orden) as fecha_orden,
       max(l.nit_proveedor_orden) as nit, max(l.proveedor) as proveedor,
       max(l.docto_referencia) as docto_referencia, max(l.estado_orden_codigo) as estado
from {schema}.{view} l
where l.fecha_orden between $1 and $2 and l.tipo_documento = any($3::text[])
group by l.co_docto, l.nro_orden
"""

_ENTRIES = """
select e.co_docto, e.docto_orden, e.referencia, e.bodega, min(e.fecha) as primera,
       max(e.fecha) as ultima, sum(e.cantidad) as cantidad,
       array_agg(distinct e.documento) as documentos
from {schema}.{entries} e
where e.documento like 'EA-%' and e.desc_motivo = 'ENTRADA POR COMPRAS'
  and e.fecha between $1 and $2
group by e.co_docto, e.docto_orden, e.referencia, e.bodega
"""


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decimal(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _day(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def bogota_start(day: date) -> datetime:
    """Midnight of the day in Bogotá, as an aware time."""

    return datetime.combine(day, time.min, tzinfo=_BOGOTA)


def line_from_row(row: Mapping) -> PurchaseLine:
    """A purchase line from a row of the query (entries and original order still empty)."""

    fulfilled = row["fecha_cumplido"]
    if isinstance(fulfilled, datetime):
        aware = fulfilled if fulfilled.tzinfo else fulfilled.replace(tzinfo=_BOGOTA)
        fulfilled_on = aware.astimezone(_BOGOTA).date()
    else:
        aware = None
        fulfilled_on = _day(fulfilled) or row["fecha_orden"]
    price = _decimal(row["precio_unit"])
    ordered = _decimal(row["cant_ordenada"])
    pending = max(_decimal(row["cant_pendiente"]), ZERO)
    gross = row["valor_bruto"]
    updated = row["fecha_hora_actualizacion"]
    return PurchaseLine(
        line_key=str(row["orden_compra_linea_key"]),
        order_key=_text(row["orden_key"]),
        document=_text(row["nro_orden"]) or "",
        co=normalize_co(row["co_docto"]) or "",
        order_date=row["fecha_orden"],
        fulfilled_at=aware,
        fulfilled_on=fulfilled_on,
        expected_on=_day(row["fecha_entrega_esperada"]),
        updated_at=updated if isinstance(updated, datetime) else None,
        warehouse=_text(row["bodega"]),
        sku=_text(row["referencia"]) or "",
        description=_text(row["descripcion"]),
        supplier_label=_text(row["proveedor"]),
        supplier_nit=normalize_nit(row["nit_proveedor_orden"]),
        supplier_name=_text(row["razon_social_proveedor_orden"]),
        qty_ordered=ordered,
        qty_received=_decimal(row["cant_entrada"]),
        qty_pending=pending,
        unit_price=price,
        value_ordered=price * ordered if gross is None else _decimal(gross),
        value_pending=price * pending,
        reference=_text(row["docto_referencia"]),
    )


def order_from_row(row: Mapping) -> OrderHeader:
    status = row["estado"]
    return OrderHeader(
        co=normalize_co(row["co_docto"]) or "",
        document=_text(row["nro_orden"]) or "",
        order_date=row["fecha_orden"],
        supplier_nit=normalize_nit(row["nit"]),
        supplier_label=_text(row["proveedor"]),
        reference=_text(row["docto_referencia"]),
        status_code=None if status is None else int(status),
    )


def entry_from_row(row: Mapping) -> EntrySummary:
    documents = row["documentos"] or []
    return EntrySummary(
        co=normalize_co(row["co_docto"]) or "",
        document=_text(row["docto_orden"]) or "",
        sku=_text(row["referencia"]) or "",
        warehouse=_text(row["bodega"]),
        first_on=row["primera"],
        last_on=row["ultima"],
        qty=_decimal(row["cantidad"]),
        documents=tuple(sorted(str(item) for item in documents if item)),
    )


class WarehousePurchaseSource:
    """The purchase order lines, headers and entries, from ``consumo``."""

    def __init__(
        self,
        connection: DataProviderConnection,
        schema: str = "consumo",
        view: str = "ordenes_compra_lineas",
        entries_view: str = "entradas_compras",
        timeout: float = 300.0,
        document_types: Sequence[str] = DOCUMENT_TYPES,
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            view (str): The purchase order lines view.
            entries_view (str): The purchase entries view.
            timeout (float): Seconds per query (45 days read in about a second and a half).
            document_types (Sequence[str]): The order documents that count («ODC»).

        Raises:
            ValueError: A name is not a SQL identifier, or no document type.
        """

        for name in (schema, view, entries_view):
            if not _IDENTIFIER.fullmatch(name):
                raise ValueError(f"Invalid identifier: {name}")
        types = [kind.strip().upper() for kind in document_types if kind and kind.strip()]
        if not types:
            raise ValueError("At least one purchase order document type is needed")
        self.connection = connection
        self.schema = schema
        self.view = view
        self.entries_view = entries_view
        self.timeout = timeout
        self.document_types = types

    async def _fetch(self, query: str, *args):
        try:
            return await self.connection.fetch(
                query, *args, timeout=self.timeout, settings={"jit": "off"}
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudieron leer las órdenes de compra del DWH; intenta de nuevo en un momento"
            ) from exc

    async def available(self) -> bool:
        rows = await self._fetch(
            "select 1 from information_schema.tables where table_schema = $1 and table_name = $2",
            self.schema,
            self.view,
        )
        return bool(rows)

    async def orders(self, since: date, until: date) -> list[OrderHeader]:
        query = _ORDERS.format(schema=self.schema, view=self.view)
        rows = await self._fetch(query, since, until, self.document_types)
        return [order_from_row(row) for row in rows]

    async def lines(self, since: date, until: date) -> list[PurchaseLine]:
        query = _LINES.format(schema=self.schema, view=self.view, fulfilled=LINE_FULFILLED)
        rows = await self._fetch(
            query,
            bogota_start(since),
            bogota_start(until + timedelta(days=1)),
            self.document_types,
        )
        return [line_from_row(row) for row in rows]

    async def entries(
        self, documents: Sequence[str], since: date, until: date
    ) -> list[EntrySummary]:
        # By date only: filtering the orders in the query took 38 s for 160 orders (2026-12-03)
        # and the days alone 0.4-10 s for two or three months, so the orders are kept here.
        wanted = {document for document in documents if document}
        if not wanted:
            return []
        query = _ENTRIES.format(schema=self.schema, entries=self.entries_view)
        rows = await self._fetch(query, since, until)
        return [entry_from_row(row) for row in rows if _text(row["docto_orden"]) in wanted]


__all__ = [
    "LINE_FULFILLED",
    "WarehousePurchaseSource",
    "bogota_start",
    "entry_from_row",
    "line_from_row",
    "order_from_row",
]
