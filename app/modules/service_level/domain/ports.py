"""What Nivel de servicio needs from the outside: the warehouse, its tables and the permissions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.service_level.domain.automatic import (
    AutomaticCandidate,
    SalesFrequency,
    SupplyRun,
    SupplyType,
)
from app.modules.service_level.domain.entities import (
    Classified,
    ClassRun,
    ClassValue,
    Group,
    LineFilters,
    LineRow,
    OrderLine,
    Reason,
    Totals,
)
from app.modules.service_level.domain.reports import ReportJob
from app.modules.service_level.domain.uploads import ReasonUpload


class ModulePolicy(Protocol):
    """Who reads and who manages one module of the catalog."""

    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...


class OrderLineSource(Protocol):
    """The lines of the fulfilled sales orders in the warehouse."""

    async def available(self) -> bool:
        """Whether the warehouse publishes the order lines yet."""
        ...

    async def lines(self, since: date, until: date) -> list[OrderLine]:
        """Every line of the orders fulfilled with an order date in the days."""
        ...


class SalesFrequencySource(Protocol):
    """The sales of the warehouse, for the MTS / MTO types (2026-12-18)."""

    async def frequencies(self, since: date, until: date) -> list[SalesFrequency]:
        """Each product with sales in a C.O. in the days: its months with net sales and its
        short description."""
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
    warehouses: Mapping[str, str]
    suppliers: Mapping[str, str]
    sellers: Mapping[str, str]


class ServiceLevelRepository(Protocol):
    """The copied lines, their reasons, the reasons' catalog and the ABCD classes."""

    # --- reasons ---

    async def reasons(self, include_inactive: bool = False) -> list[Reason]: ...

    async def get_reason(self, reason_id: UUID) -> Reason | None: ...

    async def create_reason(self, code: str, name: str, responsible: str) -> Reason: ...

    async def update_reason(
        self,
        reason_id: UUID,
        *,
        name: str | None,
        responsible: str | None,
        is_active: bool | None,
    ) -> Reason: ...

    async def responsibles(self) -> list[str]: ...

    # --- the copy of the warehouse ---

    async def store_lines(
        self, since: date, until: date, lines: Sequence[OrderLine], now: datetime
    ) -> StoreResult:
        """Upsert the lines read for the days; the days' lines not read again go away, or are
        voided when they carry a reason."""
        ...

    async def data_as_of(self) -> datetime | None: ...

    # --- reading ---

    async def page(
        self, filters: LineFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[LineRow], int]: ...

    async def totals(self, filters: LineFilters) -> Totals: ...

    async def groups(
        self,
        filters: LineFilters,
        dimension: str,
        sort: str,
        descending: bool,
        limit: int | None,
        offset: int,
    ) -> tuple[list[Group], int]: ...

    async def daily(self, filters: LineFilters) -> list[tuple[date, Totals]]: ...

    async def export_rows(self, filters: LineFilters, limit: int) -> list[tuple]:
        """The filter's lines as plain values for the Excel report, at most ``limit``."""
        ...

    async def choices(self, since: date, until: date) -> FilterChoices: ...

    # --- reasons of the lines ---

    async def lines_by_key(self, keys: Sequence[str]) -> dict[str, LineRow]: ...

    async def set_reasons(
        self,
        keys: Sequence[str],
        reason_id: UUID | None,
        note: str | None,
        actor: str,
        now: datetime,
    ) -> int: ...

    # --- automatic reasons and MTS / MTO (2026-12-18) ---

    async def automatic_candidates(
        self, since: date, max_unit_value: Decimal
    ) -> list[AutomaticCandidate]:
        """The kept pending lines fulfilled since ``since`` without a reason given by a person:
        with no reason or with an automatic one."""
        ...

    async def supplier_reason_codes(self, since: date) -> dict[tuple[str, str, date], set[str]]:
        """The reasons (codes) Nivel de servicio de proveedores has for each C.O., product and
        month (first day) of the purchase orders fulfilled since ``since``."""
        ...

    async def apply_automatic(
        self, changes: Mapping[str, tuple[str, str] | None], now: datetime
    ) -> None:
        """Line → (reason code, who) to give it automatically, or ``None`` to take the
        automatic one away. A reason a person gave meanwhile is kept."""
        ...

    async def made_to_stock(self) -> set[tuple[str, str]]:
        """The C.O. and product of every MTS product (the rest are MTO)."""
        ...

    async def replace_supply_types(self, items: Sequence[SupplyType], run: SupplyRun) -> None: ...

    async def latest_supply_run(self) -> SupplyRun | None: ...

    # --- ABCD ---

    async def class_values(self, kind: str, since: date, until: date) -> list[ClassValue]: ...

    async def replace_classes(
        self, classes: Mapping[str, Sequence[Classified]], run: ClassRun
    ) -> None: ...

    async def latest_class_run(self) -> ClassRun | None: ...

    async def pareto_items(self, filters: LineFilters, kind: str) -> list[tuple[str, Decimal]]:
        """The class and requested value of every item (product by C.O., or customer)."""
        ...

    # --- the whole months copied ---

    async def loaded_months(self) -> set[date]: ...

    async def mark_month(self, period: date, lines: int, now: datetime) -> None: ...

    # --- uploads of the area's workbook ---

    async def lines_for_documents(self, documents: Sequence[str]) -> list[LineRow]: ...

    async def create_upload(self, upload: ReasonUpload) -> None: ...

    async def finish_upload(
        self,
        upload_id: UUID,
        status: str,
        report: Mapping[str, Any] | None,
        error: str | None,
        now: datetime,
    ) -> None: ...

    async def get_upload(self, upload_id: UUID) -> ReasonUpload | None: ...

    async def uploads(self, limit: int) -> list[ReasonUpload]: ...

    # --- Excel reports ---

    async def create_report(self, report: ReportJob) -> None: ...

    async def finish_report(
        self,
        report_id: UUID,
        status: str,
        now: datetime,
        *,
        file_name: str | None = None,
        storage_key: str | None = None,
        lines: int | None = None,
        size_bytes: int | None = None,
        error: str | None = None,
    ) -> None: ...

    async def get_report(self, report_id: UUID) -> ReportJob | None: ...

    async def reports(self, requested_by: str, limit: int) -> list[ReportJob]: ...

    async def drop_reports(self, before: datetime) -> list[str]:
        """Forget the reports asked before ``before``; the files to delete."""
        ...


class ObjectStorage(Protocol):
    """The bucket the reports are kept in."""

    async def put_object(self, key: str, data: bytes, content_type: str | None = None) -> None: ...

    async def get_object(self, key: str) -> bytes: ...

    async def delete_object(self, key: str) -> None: ...


__all__ = [
    "FilterChoices",
    "ModulePolicy",
    "OrderLineSource",
    "SalesFrequencySource",
    "ServiceLevelRepository",
    "StoreResult",
]
