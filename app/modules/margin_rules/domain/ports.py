"""What Ajuste de márgenes needs from the outside."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.margin_rules.domain.entities import (
    MarginException,
    ProductMarginRow,
    ResolvedMargins,
    RuleChange,
    SupplierMargin,
)


class MarginRulesRepository(Protocol):
    async def suppliers(self) -> list[SupplierMargin]: ...

    async def save_suppliers(
        self, rows: Sequence[SupplierMargin], changes: Sequence[RuleChange]
    ) -> None:
        """Insert or update supplier margins and record their changes in one transaction."""
        ...

    async def exceptions(self) -> list[MarginException]:
        """Every exception, active or not."""
        ...

    async def get_exception(self, exception_id: UUID) -> MarginException | None: ...

    async def save_exception(
        self, exception: MarginException, change: RuleChange
    ) -> MarginException:
        """Insert or update an exception and record the change.

        Raises:
            ConflictError: If another active exception has the same supplier, scope, value
                and channel.
        """
        ...

    async def save_exceptions(self, rows: Sequence[tuple[MarginException, RuleChange]]) -> None:
        """Insert or update many exceptions with their changes, all or none.

        Raises:
            ConflictError: As :meth:`save_exception`.
        """
        ...

    async def product_rows(self) -> list[ProductMarginRow]:
        """Every product, active or not, with its current margins and rules."""
        ...

    async def supplier_names(self) -> dict[str, str]:
        """Commercial supplier names by code."""
        ...

    async def write_margins(
        self, rows: Sequence[tuple[str, ResolvedMargins]], actor: str, at: datetime
    ) -> int:
        """Write the margins and rules of the given SKUs."""
        ...

    async def log(self, change: RuleChange) -> None: ...

    def exclusive(self) -> AbstractAsyncContextManager[None]:
        """Hold the recompute lock (one recompute at a time across processes)."""
        ...

    async def is_live(self) -> bool:
        """Whether BI turned the rules on (until then no product is written)."""
        ...

    async def set_live(self, change: RuleChange) -> None: ...

    async def delete_supplier(self, supplier_code: str, change: RuleChange) -> None: ...

    async def changes(self, limit: int = 50) -> list[RuleChange]: ...


class SupplierFileResultLike(Protocol):
    rows: list[SupplierMargin]
    issues: list[str]
    conflicts: list[str]
    rows_read: int


class SupplierFileReader(Protocol):
    def __call__(self, filename: str, content: bytes) -> SupplierFileResultLike: ...


class ManagerPolicy(Protocol):
    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...
