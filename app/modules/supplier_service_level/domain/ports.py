"""What Nivel de servicio de proveedores needs from the outside: the warehouse, its tables and the
permissions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.supplier_service_level.domain.entities import (
    DashboardGroup,
    EntrySummary,
    LeadTime,
    LineFilters,
    LineRow,
    OrderCorrection,
    OrderFilters,
    OrderGroup,
    OrderHeader,
    OtifTotals,
    PurchaseLine,
    Reason,
    Totals,
)


class ModulePolicy(Protocol):
    """Who reads and who manages one module of the catalog."""

    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...


class PurchaseSource(Protocol):
    """The purchase orders and entries in the warehouse."""

    async def available(self) -> bool:
        """Whether the warehouse publishes the purchase order lines yet."""
        ...

    async def orders(self, since: date, until: date) -> list[OrderHeader]:
        """Every order (not voided) with an order date in the days."""
        ...

    async def lines(self, since: date, until: date) -> list[PurchaseLine]:
        """Every live line of the orders fulfilled in the days (Bogotá)."""
        ...

    async def entries(
        self, documents: Sequence[str], since: date, until: date
    ) -> list[EntrySummary]:
        """The purchase entries of some orders, dated in the days, by order line."""
        ...


@dataclass(frozen=True)
class StoreResult:
    upserted: int
    removed: int
    voided: int


@dataclass(frozen=True)
class FilterChoices:
    """The values the dropdowns offer for a period: code → name."""

    cos: Mapping[str, str]
    suppliers: Mapping[str, str]


@dataclass(frozen=True)
class LeadTimePage:
    items: list[LeadTime]
    total: int


class SupplierServiceLevelRepository(Protocol):
    """The copied lines and orders, the reasons, the corrections and the delivery times."""

    # --- reasons ---

    async def reasons(self, kind: str | None, include_inactive: bool = False) -> list[Reason]: ...

    async def get_reason(self, reason_id: UUID) -> Reason | None: ...

    async def create_reason(self, kind: str, code: str, name: str, responsible: str) -> Reason: ...

    async def update_reason(
        self,
        reason_id: UUID,
        *,
        name: str | None,
        code: str | None,
        responsible: str | None,
        is_active: bool | None,
    ) -> Reason: ...

    async def responsibles(self) -> list[str]: ...

    # --- the copy of the warehouse ---

    async def store_orders(
        self, orders: Sequence[OrderHeader], now: datetime, keep_existing: bool = False
    ) -> int:
        """Upsert order headers; with ``keep_existing`` only the missing ones are added."""
        ...

    async def orders_by_document(self, documents: Sequence[str]) -> dict[str, list[OrderHeader]]:
        """The copied orders with those numbers, in any C.O."""
        ...

    async def order(self, co: str, document: str) -> OrderHeader | None: ...

    async def store_lines(
        self, since: date, until: date, lines: Sequence[PurchaseLine], now: datetime
    ) -> StoreResult:
        """Upsert the lines read for the fulfilled days; the days' lines not read again go
        away, or stay voided when the platform added something to them."""
        ...

    async def data_as_of(self) -> datetime | None: ...

    async def loaded_months(self) -> set[date]: ...

    async def mark_month(self, period: date, lines: int, now: datetime) -> None: ...

    # --- reading ---

    async def page(
        self, filters: LineFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[LineRow], int]: ...

    async def totals(self, filters: LineFilters) -> Totals: ...

    async def choices(self, since: date, until: date) -> FilterChoices: ...

    async def dashboard_totals(self, filters: LineFilters) -> OtifTotals:
        """The sums of the dashboard's cards (by order and by line)."""
        ...

    async def dashboard_groups(
        self,
        filters: LineFilters,
        dimension: str,
        sort: str,
        descending: bool,
        limit: int | None,
        offset: int,
    ) -> tuple[list[DashboardGroup], int]:
        """The lines grouped by one dimension (:data:`DIMENSIONS`), with the same sums."""
        ...

    async def order_groups(
        self, filters: OrderFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[OrderGroup], int]: ...

    # --- what the platform adds ---

    async def lines_by_key(self, keys: Sequence[str]) -> dict[str, LineRow]: ...

    async def late_line_keys(self, orders: Sequence[tuple[str, str]]) -> list[str]:
        """The late lines of some orders (C.O., number), whatever their fulfilled day."""
        ...

    async def set_reasons(
        self, kind: str, keys: Sequence[str], reason_id: UUID | None, actor: str, now: datetime
    ) -> int: ...

    async def refresh_automatic_shortage(
        self, code: str, actor: str, now: datetime
    ) -> tuple[int, int]:
        """The shortage reason ``code`` on the lines with something entered and something
        pending, worked out again (a person's is kept): lines that took it, that lost it."""
        ...

    async def set_note(self, key: str, note: str | None, actor: str, now: datetime) -> None: ...

    async def set_correction(
        self, co: str, document: str, correction: OrderCorrection | None
    ) -> None: ...

    async def correction(self, co: str, document: str) -> OrderCorrection | None: ...

    # --- delivery times ---

    async def lead_times(
        self, co: str | None, q: str | None, limit: int, offset: int
    ) -> LeadTimePage: ...

    async def save_lead_times(self, items: Sequence[LeadTime], replace: bool) -> int: ...

    async def delete_lead_time(self, co: str, nit: str) -> bool: ...


__all__ = [
    "FilterChoices",
    "LeadTimePage",
    "ModulePolicy",
    "PurchaseSource",
    "StoreResult",
    "SupplierServiceLevelRepository",
]
