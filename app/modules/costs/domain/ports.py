"""What the costs services need from the outside: the warehouse, the stored novelties, the
file storage and the permission policies."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from app.modules.costs.domain.entries import EntryLine, NoveltyBrief, Placement
from app.modules.costs.domain.increases import (
    IncreaseRequest,
    IncreaseRequestPage,
    RequestLine,
    SupplierItem,
    SupportFile,
    WorkbookRows,
)
from app.modules.costs.domain.novelties import (
    KeptDifference,
    Novelty,
    NoveltyFilters,
    NoveltyPage,
    NoveltyState,
    Reason,
    StoredCreditNote,
    SyncChange,
)
from app.modules.costs.domain.supplier_novelties import (
    NoveltyDraft,
    ProductInfo,
    SupplierNovelty,
    SupplierNoveltyFilters,
    SupplierNoveltyPage,
)
from app.modules.identity.domain.principal import Principal


@dataclass(frozen=True)
class EntryWindow:
    """The purchase entry lines of some days, as the warehouse gave them."""

    lines: tuple[EntryLine, ...]
    # The warehouse publishes the previous prices over the whole history; without them they
    # are worked out inside the window.
    previous_from_warehouse: bool


class EntrySource(Protocol):
    """Purchase entries and the quotation in force on each one's day (the warehouse)."""

    async def lines(self, since: date, until: date) -> EntryWindow: ...

    async def line(self, line_key: str) -> EntryLine | None: ...

    async def lines_by_keys(self, line_keys: Sequence[str]) -> list[EntryLine]:
        """Several purchase entry lines by key, read at once (the voided ones are missing)."""
        ...

    async def centers(self) -> dict[str, str]: ...


class ModulePolicy(Protocol):
    """Who reads and who manages one module of the catalog."""

    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...


class ObjectStorage(Protocol):
    async def put_object(self, key: str, body: bytes, content_type: str | None = None) -> None: ...

    async def get_object(self, key: str) -> bytes: ...

    async def delete_object(self, key: str) -> None: ...


class Notifier(Protocol):
    """The platform's notices to other areas (``NotificationService.notify``)."""

    async def notify(
        self,
        type_key: str,
        *,
        key: str,
        title: str,
        summary: str | None = None,
        params: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        actor: Principal | None = None,
    ) -> Any:
        """Tell the areas TI routes this type to; the key makes a repeat harmless."""
        ...


class FileGuard(Protocol):
    """Turns away and cleans the credit note files (type, size, antivirus)."""

    max_attachment_bytes: int

    def refuse(self, name: str, size: int, count: int, total: int) -> str | None: ...

    async def clean(self, name: str, content: bytes) -> tuple[str, str, str, bytes]: ...


@dataclass(frozen=True)
class NewCreditNoteFile:
    """A credit note document to store, already cleaned."""

    id: UUID
    supplier_nit: str
    number: str
    original_filename: str
    content_type: str
    size_bytes: int
    storage_key: str


class NoveltyRepository(Protocol):
    """Stored novelties, their reasons, credit notes and history."""

    async def reasons(self, include_inactive: bool = False) -> list[Reason]: ...

    async def get_reason(self, reason_id: UUID) -> Reason | None: ...

    async def update_reason(
        self,
        reason_id: UUID,
        *,
        name: str | None,
        requires_credit_note: bool | None,
        is_active: bool | None,
    ) -> Reason: ...

    async def briefs_between(self, since: date, until: date) -> dict[str, NoveltyBrief]: ...

    async def placements(self, since: date | None, until: date | None) -> list[Placement]: ...

    async def get(self, novelty_id: UUID, with_events: bool = False) -> Novelty | None: ...

    async def get_by_line(self, line_key: str) -> Novelty | None: ...

    async def page(
        self, filters: NoveltyFilters, sort: str, descending: bool, page: int, size: int
    ) -> NoveltyPage: ...

    async def create(
        self, line: EntryLine, kind: str, status: str, actor: str | None, now: datetime
    ) -> UUID: ...

    async def set_reason(
        self,
        novelty_id: UUID,
        reason: Reason | None,
        status: str,
        actor: str,
        now: datetime,
        previous: str | None,
    ) -> None: ...

    async def credit_note_by_number(
        self, supplier_nit: str, number: str
    ) -> StoredCreditNote | None: ...

    async def attach_credit_note(
        self,
        novelty_id: UUID,
        *,
        existing: StoredCreditNote | None,
        new_file: NewCreditNoteFile | None,
        amount: Decimal,
        status: str,
        actor: str,
        now: datetime,
    ) -> None: ...

    async def detach_credit_note(
        self, novelty_id: UUID, status: str, actor: str, now: datetime
    ) -> StoredCreditNote | None: ...

    async def states_between(self, since: date, until: date) -> list[NoveltyState]: ...

    async def states_with_reason(self, reason_id: UUID) -> list[NoveltyState]: ...

    async def apply_sync(
        self,
        created: Sequence[tuple[EntryLine, str, str]],
        changed: Sequence[SyncChange],
        now: datetime,
    ) -> None: ...

    async def set_statuses(self, statuses: Mapping[UUID, str], now: datetime) -> None: ...

    async def kept_differences(self) -> list[KeptDifference]:
        """Every kept novelty that is or was a difference, with its stored difference."""
        ...


class ThresholdSource(Protocol):
    """The novelty threshold in force («Ajuste de criterios»)."""

    async def novelty_threshold(self) -> Decimal: ...


class CostIncrement(Protocol):
    """The quoter's increment on the cost of the General lists (module ``ajuste-costos``:
    0.004 is 0,4 % more), for the suggested prices of a notice."""

    async def general_increment(self) -> Decimal: ...


class SettingsStore(Protocol):
    """Stored parameter values and their history (the tables of ``cost_settings``)."""

    async def parameters(self) -> dict[str, tuple[Decimal, str | None, datetime | None]]: ...

    async def set_parameters(
        self, values: Mapping[str, Decimal], actor: str, at: datetime, changes: list[Any]
    ) -> None: ...

    async def changes(
        self, limit: int = 50, entities: Sequence[str] | None = None
    ) -> list[Any]: ...


class WorkbookReader(Protocol):
    """Reads a supplier's returned «MAESTRA» workbook."""

    def read(self, filename: str | None, content: bytes) -> WorkbookRows: ...


class SupplierItemSource(Protocol):
    """Active products of a commercial supplier with their quotation in force (the warehouse)."""

    async def items(
        self, supplier_code: str, skus: list[str] | None = None
    ) -> list[SupplierItem]: ...

    async def describe(self, skus: list[str]) -> dict[str, ProductInfo]:
        """What SIESA says of references whatever their state or supplier."""
        ...


@dataclass(frozen=True)
class LedgerEntry:
    """An approved line as the history of increases keeps it."""

    line_id: UUID
    sku: str
    notified_on: date
    increased_on: date
    supplier_sku: str | None
    ean: str | None
    icui_pct: Decimal | None
    ibua: Decimal | None
    old_cost: Decimal | None
    old_cost_with_tax: Decimal | None
    new_cost: Decimal
    new_cost_with_tax: Decimal
    variation_amount: Decimal | None
    variation_pct: Decimal | None
    status: str | None
    observations: str | None
    margin_pct: Decimal | None
    price: Decimal | None
    # ``NACIONAL`` or one regional: a ``RESTO`` line becomes one entry per regional it covers.
    regional: str = "NACIONAL"


@dataclass(frozen=True)
class LedgerRow:
    """What the history keeps of an approved line: when SIESA got it, its list price and what
    that price came from (the new cost and the «Lista 1» margin)."""

    id: UUID
    sku: str
    system_updated_on: date | None
    price: Decimal | None
    variation_pct: Decimal | None
    status: str | None
    new_cost: Decimal | None = None
    new_cost_with_tax: Decimal | None = None
    margin_pct: Decimal | None = None


class IncreaseLedger(Protocol):
    """The history of increases of the products (``commercial_masters``)."""

    async def margins(self, skus: Sequence[str]) -> dict[str, Decimal | None]: ...

    async def rows(self, ids: Sequence[UUID]) -> dict[UUID, LedgerRow]: ...

    async def record(
        self, entries: Sequence[LedgerEntry], actor: str, now: datetime
    ) -> dict[UUID, UUID]: ...


class IncreaseRepository(Protocol):
    """The suppliers' increase requests and their lines."""

    async def create(self, request: IncreaseRequest) -> None: ...

    async def page(
        self, status: str | None, supplier: str | None, page: int, size: int
    ) -> IncreaseRequestPage: ...

    async def get(self, request_id: UUID, with_lines: bool = True) -> IncreaseRequest | None: ...

    async def update_line(self, request_id: UUID, line: RequestLine, now: datetime) -> None: ...

    async def set_support(
        self, request_id: UUID, support: SupportFile | None, now: datetime
    ) -> None: ...

    async def decide(
        self,
        request_id: UUID,
        status: str,
        actor: str,
        now: datetime,
        note: str | None,
        ledger_ids: Mapping[UUID, UUID],
    ) -> None: ...

    # --- supplier novelties ---

    async def record_novelties(
        self,
        supplier_code: str,
        supplier_name: str | None,
        drafts: Sequence[NoveltyDraft],
        request_id: UUID | None,
        file_name: str | None,
        actor: str,
        day: date,
        now: datetime,
    ) -> int:
        """Keep the novelties of a workbook: one row per supplier, reference and kind, refreshed
        when reported again. Returns how many rows were written."""
        ...

    async def novelties(
        self, filters: SupplierNoveltyFilters, page: int, size: int
    ) -> SupplierNoveltyPage: ...

    async def novelties_for(
        self,
        *,
        ids: Sequence[UUID] = (),
        request_ids: Sequence[UUID] = (),
        filters: SupplierNoveltyFilters | None = None,
        kind: str | None = None,
        limit: int,
    ) -> list[SupplierNovelty]:
        """Novelties by id, by the request that last reported them, or by filters."""
        ...


__all__ = [
    "CostIncrement",
    "SettingsStore",
    "ThresholdSource",
    "EntrySource",
    "IncreaseLedger",
    "IncreaseRepository",
    "LedgerEntry",
    "LedgerRow",
    "SupplierItemSource",
    "WorkbookReader",
    "EntryWindow",
    "FileGuard",
    "ModulePolicy",
    "NewCreditNoteFile",
    "Notifier",
    "NoveltyRepository",
    "ObjectStorage",
]
