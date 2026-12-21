"""Ports of the retained orders validator."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.principal import Principal
from app.modules.order_validation.domain.entities import (
    Agreement,
    Batch,
    BatchPage,
    CustomerScope,
    InventoryInfo,
    LineResult,
    ManualApproval,
    OrderLine,
    ProductInfo,
    StoredLine,
)


class OrderFileReader(Protocol):
    """Turns an uploaded spreadsheet into order lines."""

    def read(self, filename: str, content: bytes) -> list[OrderLine]: ...


class AgreementSource(Protocol):
    """The supports master and the commercial masters, read-only."""

    async def agreements(
        self, supplier_codes: Sequence[str], skus: Sequence[str], nits: Sequence[str]
    ) -> list[Agreement]: ...

    async def products(self, skus: Sequence[str]) -> dict[str, ProductInfo]: ...

    async def customers(self, nits: Sequence[str]) -> dict[str, CustomerScope]: ...

    async def branch_scope(self, nit: str, branch_id: str) -> CustomerScope | None: ...


class InventorySource(Protocol):
    """SIESA's inventory snapshot by warehouse (the warehouse, read-only)."""

    async def inventory(
        self, items: Sequence[tuple[str, str]]
    ) -> dict[tuple[str, str], InventoryInfo]:
        """The products in their warehouses, keyed by ``(sku, WAREHOUSE)`` (code upper-cased)."""
        ...


class SettlementSource(Protocol):
    """How each supplier settles its supports (Ajuste de criterios, 2026-12-14)."""

    async def full_support_suppliers(self) -> frozenset[str]:
        """Codes of the suppliers whose supports count in full, discount or not."""
        ...


class NegotiationSource(Protocol):
    """«Umbral de negociación» of Ajuste de criterios (2026-12-21)."""

    async def negotiation_threshold(self) -> Decimal:
        """Points under its target a line may be and still pass, as a fraction (0.01 = 1)."""
        ...


class SellerTeamSource(Protocol):
    """The sales team of each salesperson, from the reps master (the warehouse, read-only)."""

    async def teams(self, names: Sequence[str]) -> dict[str, str]:
        """The team of each salesperson, keyed by :func:`rules.seller_key` of the name; a name
        the master does not have is left out.

        Raises:
            DependencyUnavailableError: The warehouse could not be read.
        """
        ...


class BatchRepository(Protocol):
    """Uploaded files, their lines and the latest result of each line."""

    async def create(
        self,
        batch_id: UUID,
        file_name: str,
        actor: str,
        now: datetime,
        lines: Sequence[tuple[OrderLine, LineResult]],
        margin_threshold: Decimal,
        threshold_scope: str = "pedido",
    ) -> Batch: ...

    async def get(self, batch_id: UUID) -> Batch | None: ...

    async def list(self, page: int, size: int) -> BatchPage: ...

    async def lines(self, batch_id: UUID) -> list[StoredLine]: ...

    async def save_results(
        self,
        batch_id: UUID,
        results: Sequence[tuple[UUID, LineResult]],
        actor: str,
        now: datetime,
        margin_threshold: Decimal,
        threshold_scope: str = "pedido",
    ) -> Batch: ...

    async def set_threshold(
        self, batch_id: UUID, margin_threshold: Decimal, threshold_scope: str = "pedido"
    ) -> Batch | None: ...

    async def approvals(self, batch_id: UUID) -> dict[str, ManualApproval]: ...

    async def approve(self, batch_id: UUID, approvals: Sequence[ManualApproval]) -> Batch: ...

    async def remove_approval(self, batch_id: UUID, document: str) -> bool: ...

    async def delete(self, batch_id: UUID) -> bool: ...


class ManagerPolicy(Protocol):
    """Decides who may upload files and re-run the validation."""

    async def is_manager(self, principal: Principal) -> bool: ...


class Calendar(Protocol):
    """Business calendar."""

    def today(self) -> date: ...
