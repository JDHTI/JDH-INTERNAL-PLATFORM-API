"""In-memory doubles of the supplier increase ports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.errors import NotFoundError
from app.modules.costs.domain.increases import (
    REQUEST_STATUSES,
    IncreaseRequest,
    IncreaseRequestPage,
    RequestLine,
    SupplierItem,
    with_coverage,
    with_tax,
)
from app.modules.costs.domain.ports import LedgerEntry, LedgerRow
from app.modules.costs.domain.supplier_novelties import (
    KINDS,
    ProductInfo,
    SupplierNovelty,
    SupplierNoveltyPage,
)

D = Decimal


def item(
    sku: str,
    old_cost: str | None = "1000",
    icui: str | None = None,
    ibua: str | None = None,
    description: str | None = None,
) -> SupplierItem:
    old = None if old_cost is None else D(old_cost)
    fraction = None if icui is None else D(icui)
    per_unit = None if ibua is None else D(ibua)
    return SupplierItem(
        sku=sku,
        supplier_sku=f"0{sku}",
        ean=f"770{sku}",
        nit="890928577",
        supplier_label="50 - ASCENDER S.A.",
        description=description or f"Producto {sku}",
        pack_factor=D("6"),
        state="Activo",
        category="ALIMENTOS",
        tax_group="1614",
        icui_pct=fraction,
        ibua=per_unit,
        old_cost=old,
        old_cost_with_tax=with_tax(old, fraction, per_unit),
    )


class FakeItems:
    def __init__(
        self, *items: SupplierItem, code: str = "50", others: Sequence[ProductInfo] = ()
    ) -> None:
        self.code = code
        self.list = list(items)
        # Products SIESA knows that are not active ones of the supplier.
        self.others = {info.sku: info for info in others}

    async def items(self, supplier_code: str, skus=None) -> list[SupplierItem]:
        if supplier_code != self.code:
            return []
        return [i for i in self.list if skus is None or i.sku in skus]

    async def describe(self, skus) -> dict[str, ProductInfo]:
        found = {sku: info for sku, info in self.others.items() if sku in skus}
        for active in self.list:
            if active.sku in skus:
                found[active.sku] = ProductInfo(active.sku, active.description, True, self.code)
        return found


class FakeLedger:
    def __init__(self, margins: Mapping[str, Decimal | None] | None = None) -> None:
        self.margin_by_sku = dict(margins or {})
        self.entries: list[LedgerEntry] = []
        # History row id → its entry and the day SIESA got it (``load``).
        self.history: dict[UUID, tuple[LedgerEntry, date | None]] = {}

    async def margins(self, skus: Sequence[str]) -> dict[str, Decimal | None]:
        return {sku: self.margin_by_sku.get(sku) for sku in skus}

    async def record(self, entries, actor: str, now: datetime) -> dict[UUID, UUID]:
        self.entries.extend(entries)
        first: dict[UUID, UUID] = {}
        for entry in entries:
            row_id = uuid4()
            self.history[row_id] = (entry, None)
            first.setdefault(entry.line_id, row_id)
        return first

    def load(self, day: date, *skus: str) -> None:
        """SIESA got these references' increases (all of them without ``skus``)."""

        for row_id, (entry, _) in list(self.history.items()):
            if not skus or entry.sku in skus:
                self.history[row_id] = (entry, day)

    async def rows(self, ids) -> dict[UUID, LedgerRow]:
        return {
            row_id: LedgerRow(
                row_id,
                entry.sku,
                loaded,
                entry.price,
                entry.variation_pct,
                entry.status,
                entry.new_cost,
                entry.new_cost_with_tax,
                entry.margin_pct,
            )
            for row_id, (entry, loaded) in self.history.items()
            if row_id in ids
        }


class FakeIncreaseRepository:
    def __init__(self) -> None:
        self.requests: dict[UUID, IncreaseRequest] = {}
        self.novelty_rows: dict[tuple[str, str, str], SupplierNovelty] = {}

    async def record_novelties(
        self, supplier_code, supplier_name, drafts, request_id, file_name, actor, day, now
    ) -> int:
        unique = {(draft.sku, draft.kind): draft for draft in drafts}
        for (sku, kind), draft in unique.items():
            key = (supplier_code, sku, kind)
            before = self.novelty_rows.get(key)
            self.novelty_rows[key] = SupplierNovelty(
                id=before.id if before else uuid4(),
                supplier_code=supplier_code,
                supplier_name=supplier_name,
                sku=sku,
                kind=kind,
                description=draft.description or (before.description if before else None),
                observation=draft.observation,
                item_state=draft.item_state,
                request_id=request_id,
                file_name=file_name,
                row_number=draft.row_number,
                first_reported_on=before.first_reported_on if before else day,
                last_reported_on=day,
                times_reported=(before.times_reported if before else 0) + 1,
                reported_by=actor,
                updated_at=now,
            )
        return len(unique)

    def _matching(self, filters) -> list[SupplierNovelty]:
        items = list(self.novelty_rows.values())
        if filters is None:
            return items
        return [
            n
            for n in items
            if (not filters.supplier or n.supplier_code == filters.supplier)
            and (not filters.kind or n.kind == filters.kind)
            and (not filters.observation or n.observation == filters.observation)
            and (
                not filters.q
                or n.sku.startswith(filters.q)
                or filters.q.lower() in (n.description or "").lower()
            )
        ]

    async def novelties(self, filters, page, size) -> SupplierNoveltyPage:
        items = self._matching(filters)
        counts = {kind: 0 for kind in KINDS}
        for novelty in self._matching(replace(filters, kind=None)):
            counts[novelty.kind] += 1
        start = (page - 1) * size
        return SupplierNoveltyPage(
            tuple(items[start : start + size]), len(items), page, size, counts
        )

    async def novelties_for(
        self, *, ids=(), request_ids=(), filters=None, kind=None, limit
    ) -> list[SupplierNovelty]:
        if not ids and not request_ids and filters is None and not kind:
            return []
        found = [
            n
            for n in self._matching(filters)
            if (not ids or n.id in ids)
            and (not request_ids or n.request_id in request_ids)
            and (not kind or n.kind == kind)
        ]
        return found[:limit]

    async def create(self, request: IncreaseRequest) -> None:
        self.requests[request.id] = request

    async def page(self, status, supplier, page, size) -> IncreaseRequestPage:
        items = [r for r in self.requests.values() if not supplier or r.supplier_code == supplier]
        counts = {value: sum(1 for r in items if r.status == value) for value in REQUEST_STATUSES}
        chosen = [r for r in items if not status or r.status == status]
        chosen.sort(key=lambda r: r.created_at, reverse=True)
        start = (page - 1) * size
        return IncreaseRequestPage(
            tuple(chosen[start : start + size]), len(chosen), page, size, counts
        )

    async def get(self, request_id: UUID, with_lines: bool = True) -> IncreaseRequest | None:
        request = self.requests.get(request_id)
        if request is None:
            return None
        lines = tuple(with_coverage(request.lines))
        return replace(
            request,
            line_count=len(lines),
            accepted_count=sum(1 for line in lines if line.accepted),
            lines=lines if with_lines else (),
        )

    async def update_line(self, request_id: UUID, line: RequestLine, now) -> None:
        request = self.requests[request_id]
        if not any(item.id == line.id for item in request.lines):
            raise NotFoundError("Línea no encontrada")
        lines = tuple(line if item.id == line.id else item for item in request.lines)
        self.requests[request_id] = replace(request, lines=lines)

    async def set_support(self, request_id: UUID, support, now) -> None:
        if request_id not in self.requests:
            raise NotFoundError("Solicitud no encontrada")
        self.requests[request_id] = replace(self.requests[request_id], support=support)

    async def decide(self, request_id, status, actor, now, note, ledger_ids) -> None:
        request = self.requests[request_id]
        lines = tuple(replace(line, ledger_id=ledger_ids.get(line.id)) for line in request.lines)
        self.requests[request_id] = replace(
            request,
            status=status,
            decided_by=actor,
            decided_at=now,
            decision_note=note,
            lines=lines,
        )
