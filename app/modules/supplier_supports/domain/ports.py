"""Ports of the supplier supports module."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from app.modules.commercial_masters.domain.entities import (
    CommercialSupplier,
    CustomerRef,
    ProductRef,
    TargetMargin,
)
from app.modules.identity.domain.principal import Principal
from app.modules.salespeople.domain.entities import RosterEntry
from app.modules.supplier_supports.domain.attachments import (
    Attachment,
    FileUpload,
    RequestAttachment,
    StoredDocument,
    ViewLink,
)
from app.modules.supplier_supports.domain.entities import (
    Conflict,
    LoadPlan,
    LoadResult,
    Support,
    SupportData,
    SupportRow,
    Trace,
)
from app.modules.supplier_supports.domain.filters import SearchSpec
from app.modules.supplier_supports.domain.overlap import Supersede


class SupportRepository(Protocol):
    """Persistence of supports and their tiers.

    Every write queues the support's new version for the DWH in the same transaction;
    ``trace`` says what wrote it (``vocabulary.ORIGINS``) and the bulk load, if any.
    """

    async def create(
        self,
        support_id: UUID,
        data: SupportData,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> Support: ...

    async def create_many(
        self,
        items: Sequence[tuple[UUID, SupportData]],
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> list[Support]: ...

    async def get(self, support_id: UUID) -> Support | None: ...

    async def get_row(self, support_id: UUID) -> SupportRow | None: ...

    async def update(
        self,
        support_id: UUID,
        data: SupportData,
        expected_version: int,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> Support: ...

    async def overlapping(self, data: SupportData, exclude: Sequence[UUID] = ()) -> list[Support]:
        """Live supports of the same class and scope whose validity crosses ``data``'s."""
        ...

    async def pricing_context(
        self, product_sku: str | None, customer_nit: str | None
    ) -> tuple[dict[str, Any], Any, str | None, str | None]:
        """Product margins, pack factor, customer margin list and group (form preview)."""
        ...

    async def live_in_groups(self, kinds: Sequence[str]) -> list[Support]:
        """Live supports sharing supplier, class, customer and SKU with another live one."""
        ...

    async def supersede(
        self, items: Sequence[Supersede], actor: str, now: datetime
    ) -> list[Support]:
        """Expire or void several supports in one transaction (all or none)."""
        ...

    async def void(
        self,
        support_id: UUID,
        reason: str,
        expected_version: int,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
    ) -> Support: ...

    async def live_for_suppliers(self, supplier_ids: Sequence[UUID]) -> list[Support]:
        """Supports of these suppliers that are not voided (the bulk load matches against them)."""
        ...

    async def apply_load(self, plan: LoadPlan, actor: str, now: datetime) -> LoadResult:
        """Write a whole bulk load in one transaction: its record, creations, updates and
        expirations, each queued for the DWH. Any version mismatch aborts everything."""
        ...

    async def search(self, spec: SearchSpec) -> tuple[list[SupportRow], int]: ...

    async def search_ids(self, spec: SearchSpec, limit: int | None) -> list[UUID]: ...

    async def with_group_copies(self, ids: Sequence[UUID]) -> list[UUID]:
        """``ids`` plus the other copies of the business group's supports among them."""
        ...

    async def get_by_source_key(self, source_key: str) -> Support | None: ...

    async def existing_source_keys(self, keys: Sequence[str]) -> set[str]: ...

    async def conflicts(self, support_id: UUID) -> list[Conflict]: ...

    async def scope_values(self) -> dict[str, list[str]]: ...

    async def seller_codes(self) -> set[str]:
        """The codes of the salespeople with active customers in the master."""
        ...

    async def customers_of(self, nits: Sequence[str], salesperson_codes: Sequence[str]) -> set[str]:
        """The NITs (of ``nits``) with a branch of one of these salespeople."""
        ...

    async def branch_of(self, nit: str, branch_id: str, salesperson_codes: Sequence[str]) -> bool:
        """Whether that branch of the NIT belongs to one of these salespeople."""
        ...

    async def in_groups_of(self, group: str, salesperson_codes: Sequence[str]) -> bool:
        """Whether one of these salespeople has a customer of this business group."""
        ...

    async def state_counts(self, spec: SearchSpec) -> dict[str, int]:
        """How many supports of the search are in each state on ``spec.active_on``, whatever
        ``spec.state`` and ``spec.validity`` say: ``vigente``, ``por_vencer`` (part of
        ``vigente``), ``programado``, ``vencido``, ``inactivo`` and ``total``."""
        ...


class CustomerScope(Protocol):
    """The customers a person works on (the salespeople module's ``SalesScope``)."""

    scope: str
    # Salesperson codes; ``None`` means every customer.
    codes: tuple[str, ...] | None


class CustomerScopeResolver(Protocol):
    """Decides each person's customers from their role and salesperson links."""

    async def scope_for(self, principal: Principal) -> CustomerScope: ...


class MasterLookup(Protocol):
    """The masters a support points to."""

    async def products_by_sku(self, skus: Sequence[str]) -> dict[str, ProductRef]: ...

    async def commercial_suppliers_by_code(self, codes: Sequence[str]) -> dict[str, UUID]: ...

    async def commercial_suppliers_by_name(self, query: str) -> list[CommercialSupplier]: ...

    async def commercial_supplier_names(
        self, ids: Sequence[UUID]
    ) -> dict[UUID, tuple[str, str]]: ...

    async def customer_names(self, nits: Sequence[str]) -> dict[str, str]: ...

    async def customers(self, nits: Sequence[str]) -> dict[str, CustomerRef]: ...

    async def target_margins(
        self, nit: str | None, skus: Sequence[str]
    ) -> dict[str, TargetMargin]: ...

    async def products_by_supplier_sku(
        self, supplier_id: UUID, supplier_skus: Sequence[str]
    ) -> dict[str, list[ProductRef]]: ...

    async def business_group_members(self, groups: Sequence[str]) -> dict[str, list[tuple]]: ...

    async def business_groups(self, query: str, limit: int) -> list[tuple[str, int]]: ...

    async def product_categories(self) -> list[str]:
        """The categories present in the products master (a category exception's options)."""
        ...


class AttachmentRepository(Protocol):
    """Persistence of the links between supports and documents."""

    async def link_many(
        self, pairs: Sequence[tuple[UUID, UUID]], actor: str, now: datetime
    ) -> int: ...

    async def unlink(self, support_id: UUID, document_id: UUID) -> bool: ...

    async def list_for_support(self, support_id: UUID) -> list[Attachment]: ...

    async def get_link(self, support_id: UUID, document_id: UUID) -> Attachment | None: ...

    async def existing_supports(self, ids: Sequence[UUID]) -> set[UUID]: ...

    async def supplier_codes(self, ids: Sequence[UUID]) -> list[str]: ...


class RequestAttachmentRepository(Protocol):
    """Persistence of the links between internal support requests and documents."""

    async def link_many(
        self, request_id: UUID, document_ids: Sequence[UUID], actor: str, now: datetime
    ) -> int: ...

    async def unlink(self, request_id: UUID, document_id: UUID) -> bool: ...

    async def list_for_request(self, request_id: UUID) -> list[RequestAttachment]: ...

    async def get_link(self, request_id: UUID, document_id: UUID) -> RequestAttachment | None: ...

    async def is_linked(self, document_id: UUID) -> bool: ...


class SupportDocumentStore(Protocol):
    """Keeps support files in the document manager, in the supports folder."""

    async def store(
        self,
        principal: Principal,
        upload: FileUpload,
        *,
        name: str | None,
        description: str | None,
        tags: Sequence[str],
    ) -> StoredDocument: ...

    async def fetch(self, principal: Principal, document_id: UUID) -> StoredDocument: ...

    async def discard(self, principal: Principal, document_id: UUID) -> None: ...

    async def view_link(
        self, principal: Principal, document_id: UUID, *, inline: bool
    ) -> ViewLink: ...


class SupportFileReader(Protocol):
    """Reads the cells of an uploaded file, one ``(title, rows)`` per sheet."""

    def read(
        self, filename: str, content: bytes, sheet: str | None = None
    ) -> list[tuple[str, list[list[Any]]]]: ...


class ManagerPolicy(Protocol):
    """Decides who may create, edit and void supports, and who may read them."""

    async def is_manager(self, principal: Principal) -> bool: ...

    async def can_read(self, principal: Principal) -> bool: ...


class Calendar(Protocol):
    """Business calendar."""

    def today(self) -> date: ...


class SupplierMinimumSource(Protocol):
    """The general «Mínimo apoyado por proveedor» of the Ajuste de criterios (2026-12-10):
    the supplier's minimum margin of a % Margen Garantizado that brings none of its own."""

    async def supplier_minimum(self) -> Decimal: ...


class PeopleNames(Protocol):
    """The names of the platform users, for the audit of who created or changed a support
    (stored by email)."""

    async def names_by_email(self, emails: Sequence[str]) -> dict[str, str]: ...


class ScopeOptionsSource(Protocol):
    """The values a support's scope may take, from the masters (2026-12-10): regionals,
    business units and channels of the active customers, and the warehouses."""

    async def scope_options(self) -> dict[str, Any]: ...


class SalespeopleSource(Protocol):
    """The sales force of the data warehouse, for the filters of the master."""

    async def sellers(self) -> list[RosterEntry]:
        """Every salesperson with their team and regional."""
        ...
