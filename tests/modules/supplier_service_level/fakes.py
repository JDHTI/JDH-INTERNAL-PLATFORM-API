"""Doubles of Nivel de servicio de proveedores: the warehouse, a permission and line builders."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.modules.supplier_service_level.domain.entities import (
    EntrySummary,
    OrderHeader,
    PurchaseLine,
)

TODAY = date(2026, 12, 2)
NOW = datetime(2026, 12, 2, 15, tzinfo=UTC)
_BOGOTA = ZoneInfo("America/Bogota")


class FakePolicy:
    def __init__(self, managers: set[str] | None = None, readers: set[str] | None = None):
        self.managers = managers or set()
        self.readers = readers or set()

    async def is_manager(self, principal) -> bool:
        return principal.email in self.managers

    async def can_read(self, principal) -> bool:
        return principal.email in self.readers


def line(
    key: str,
    *,
    document: str = "ODC-100",
    co: str = "001",
    ordered_on: date = date(2026, 11, 20),
    fulfilled_on: date = date(2026, 12, 1),
    sku: str = "1001",
    warehouse: str = "MDE1",
    nit: str = "860002130",
    ordered: str = "10",
    received: str | None = None,
    price: str = "100",
    reference: str | None = None,
    label: str = "396 - NESTLE DE COLOMBIA S.A.",
) -> PurchaseLine:
    qty = Decimal(ordered)
    got = qty if received is None else Decimal(received)
    pending = max(qty - got, Decimal(0))
    unit = Decimal(price)
    return PurchaseLine(
        line_key=key,
        order_key=f"{co}-{document}",
        document=document,
        co=co,
        order_date=ordered_on,
        fulfilled_at=datetime.combine(fulfilled_on, time(9), tzinfo=_BOGOTA),
        fulfilled_on=fulfilled_on,
        expected_on=None,
        updated_at=None,
        warehouse=warehouse,
        sku=sku,
        description=f"Item {sku}",
        supplier_label=label,
        supplier_nit=nit,
        supplier_name="NESTLE DE COLOMBIA SA",
        qty_ordered=qty,
        qty_received=got,
        qty_pending=pending,
        unit_price=unit,
        value_ordered=unit * qty,
        value_pending=unit * pending,
        reference=reference,
    )


def entry(
    of: PurchaseLine, first_on: date, last_on: date | None = None, qty: str | None = None
) -> EntrySummary:
    return EntrySummary(
        co=of.co,
        document=of.document,
        sku=of.sku,
        warehouse=of.warehouse,
        first_on=first_on,
        last_on=last_on or first_on,
        qty=of.qty_received if qty is None else Decimal(qty),
        documents=(f"EA-{of.line_key}",),
    )


def header(
    document: str,
    *,
    co: str = "001",
    ordered_on: date = date(2026, 11, 1),
    nit: str = "860002130",
    reference: str | None = None,
) -> OrderHeader:
    return OrderHeader(
        co=co,
        document=document,
        order_date=ordered_on,
        supplier_nit=nit,
        supplier_label=None,
        reference=reference,
    )


class FakeSource:
    """The warehouse: lines by fulfilled day, order headers and entries."""

    def __init__(
        self,
        lines: list[PurchaseLine] | None = None,
        headers: list[OrderHeader] | None = None,
        entries: list[EntrySummary] | None = None,
        available: bool = True,
    ) -> None:
        self.rows = list(lines or [])
        self.headers = list(headers or [])
        self.entry_rows = list(entries or [])
        self.is_available = available
        self.line_reads: list[tuple[date, date]] = []

    async def available(self) -> bool:
        return self.is_available

    async def orders(self, since: date, until: date) -> list[OrderHeader]:
        return [item for item in self.headers if since <= item.order_date <= until]

    async def lines(self, since: date, until: date) -> list[PurchaseLine]:
        self.line_reads.append((since, until))
        return [item for item in self.rows if since <= item.fulfilled_on <= until]

    async def entries(self, documents, since: date, until: date) -> list[EntrySummary]:
        wanted = set(documents)
        return [
            item
            for item in self.entry_rows
            if item.document in wanted and since <= item.last_on and item.first_on <= until
        ]
