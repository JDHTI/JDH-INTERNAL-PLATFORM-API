"""PostgreSQL repository of the suppliers' increase requests."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import case, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.errors import NotFoundError
from app.infrastructure.database import Database
from app.modules.commercial_masters.infrastructure.models import PriceIncreaseModel
from app.modules.costs.domain.increases import (
    REQUEST_STATUSES,
    IncreaseRequest,
    IncreaseRequestPage,
    RequestLine,
    SupportFile,
    with_coverage,
)
from app.modules.costs.domain.supplier_novelties import (
    KINDS,
    NoveltyDraft,
    SupplierNovelty,
    SupplierNoveltyFilters,
    SupplierNoveltyPage,
)
from app.modules.costs.infrastructure.models import (
    CostIncreaseLineModel,
    CostIncreaseRequestModel,
    CostSupplierNoveltyModel,
)

Q = CostIncreaseRequestModel
L = CostIncreaseLineModel
H = PriceIncreaseModel
N = CostSupplierNoveltyModel


def _novelty(model: CostSupplierNoveltyModel) -> SupplierNovelty:
    return SupplierNovelty(
        id=model.id,
        supplier_code=model.supplier_code,
        supplier_name=model.supplier_name,
        sku=model.sku,
        kind=model.kind,
        description=model.description,
        observation=model.observation,
        item_state=model.item_state,
        request_id=model.request_id,
        file_name=model.file_name,
        row_number=model.row_number,
        first_reported_on=model.first_reported_on,
        last_reported_on=model.last_reported_on,
        times_reported=model.times_reported,
        reported_by=model.reported_by,
        updated_at=model.updated_at,
    )


_CHUNK = 1000
_LINE_FIELDS = (
    "row_number",
    "sku",
    "supplier_sku",
    "ean",
    "description",
    "pack_factor",
    "category",
    "tax_group",
    "icui_pct",
    "ibua",
    "old_cost",
    "old_cost_with_tax",
    "new_cost",
    "new_cost_with_tax",
    "variation_amount",
    "variation_pct",
    "change",
    "increased_on",
    "regular_discount_pct",
    "regional",
    "public_price",
    "observation",
    "accepted",
)


def _line_row(request_id: UUID, line: RequestLine) -> dict:
    return {
        "id": line.id,
        "request_id": request_id,
        **{name: getattr(line, name) for name in _LINE_FIELDS},
    }


def _line(model: CostIncreaseLineModel) -> RequestLine:
    return RequestLine(
        id=model.id,
        ledger_id=model.ledger_id,
        **{name: getattr(model, name) for name in _LINE_FIELDS},
    )


def _support(model: CostIncreaseRequestModel) -> SupportFile | None:
    if not model.support_storage_key:
        return None
    return SupportFile(
        file_name=model.support_file_name or "soporte",
        content_type=model.support_content_type or "application/octet-stream",
        size_bytes=model.support_size_bytes or 0,
        storage_key=model.support_storage_key,
        uploaded_by=model.support_uploaded_by or model.created_by,
        uploaded_at=model.support_uploaded_at or model.created_at,
    )


def _support_values(support: SupportFile | None) -> dict:
    return {
        "support_file_name": support.file_name if support else None,
        "support_content_type": support.content_type if support else None,
        "support_size_bytes": support.size_bytes if support else None,
        "support_storage_key": support.storage_key if support else None,
        "support_uploaded_by": support.uploaded_by if support else None,
        "support_uploaded_at": support.uploaded_at if support else None,
    }


def _request(
    model: CostIncreaseRequestModel, counts: tuple[int, int, int], lines=()
) -> IncreaseRequest:
    return IncreaseRequest(
        id=model.id,
        supplier_code=model.supplier_code,
        supplier_name=model.supplier_name,
        source=model.source,
        status=model.status,
        file_name=model.file_name,
        storage_key=model.storage_key,
        note=model.note,
        created_by=model.created_by,
        created_at=model.created_at,
        decided_by=model.decided_by,
        decided_at=model.decided_at,
        decision_note=model.decision_note,
        line_count=counts[0],
        accepted_count=counts[1],
        loaded_count=counts[2],
        lines=tuple(lines),
        support=_support(model),
    )


class SqlAlchemyIncreaseRepository:
    """Requests with their lines."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): The platform database.
        """

        self.database = database

    async def create(self, request: IncreaseRequest) -> None:
        """Store a request and its lines in one transaction."""

        lines = [_line_row(request.id, line) for line in request.lines]
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                insert(Q).values(
                    id=request.id,
                    supplier_code=request.supplier_code,
                    supplier_name=request.supplier_name,
                    source=request.source,
                    status=request.status,
                    file_name=request.file_name,
                    storage_key=request.storage_key,
                    note=request.note,
                    created_by=request.created_by,
                    created_at=request.created_at,
                    updated_at=request.created_at,
                    **_support_values(request.support),
                )
            )
            for start in range(0, len(lines), _CHUNK):
                await session.execute(insert(L), lines[start : start + _CHUNK])

    def _counts(self):
        # Lines whose history row SIESA already has (read, never written, from the history).
        return (
            select(
                L.request_id,
                func.count().label("lines"),
                func.count(case((L.accepted.is_(True), 1))).label("accepted"),
                func.count(case((H.system_updated_on.is_not(None), 1))).label("loaded"),
            )
            .outerjoin(H, H.id == L.ledger_id)
            .group_by(L.request_id)
            .subquery()
        )

    async def page(
        self, status: str | None, supplier: str | None, page: int, size: int
    ) -> IncreaseRequestPage:
        """The requests, the latest first, with the counts by status of the supplier filter.

        Args:
            status (str | None): ``en_revision``, ``aprobada`` or ``rechazada``.
            supplier (str | None): Commercial supplier code.
            page (int): Page, from 1.
            size (int): Rows per page.

        Returns:
            IncreaseRequestPage: The requests without their lines, and the counts.
        """

        counts = self._counts()
        listing = select(Q, counts.c.lines, counts.c.accepted, counts.c.loaded).outerjoin(
            counts, counts.c.request_id == Q.id
        )
        counting = select(*(func.count(case((Q.status == value, 1))) for value in REQUEST_STATUSES))
        total = select(func.count()).select_from(Q)
        if supplier:
            listing = listing.where(Q.supplier_code == supplier)
            counting = counting.where(Q.supplier_code == supplier)
            total = total.where(Q.supplier_code == supplier)
        if status:
            listing = listing.where(Q.status == status)
            total = total.where(Q.status == status)
        listing = listing.order_by(Q.created_at.desc(), Q.id).offset((page - 1) * size).limit(size)
        async with self.database.session_factory() as session:
            rows = (await session.execute(listing)).all()
            by_status = (await session.execute(counting)).one()
            count = (await session.execute(total)).scalar_one()
        status_counts = dict(
            zip(REQUEST_STATUSES, (int(value) for value in by_status), strict=True)
        )
        return IncreaseRequestPage(
            items=tuple(
                _request(model, (lines or 0, accepted or 0, loaded or 0))
                for model, lines, accepted, loaded in rows
            ),
            total=int(count),
            page=page,
            size=size,
            counts=status_counts,
        )

    async def get(self, request_id: UUID, with_lines: bool = True) -> IncreaseRequest | None:
        """A request, with its lines (by sheet row, then reference) and the regionals each one
        covers, when asked."""

        async with self.database.session_factory() as session:
            model = await session.get(Q, request_id)
            if model is None:
                return None
            line_models = list(
                await session.scalars(
                    select(L)
                    .where(L.request_id == request_id)
                    .order_by(L.row_number.nulls_last(), L.sku, L.regional)
                )
            )
            loaded = (
                await session.execute(
                    select(func.count())
                    .select_from(L)
                    .join(H, H.id == L.ledger_id)
                    .where(L.request_id == request_id, H.system_updated_on.is_not(None))
                )
            ).scalar_one()
        counts = (
            len(line_models),
            sum(1 for line in line_models if line.accepted),
            int(loaded),
        )
        lines = with_coverage([_line(line) for line in line_models]) if with_lines else []
        return _request(model, counts, lines)

    async def update_line(self, request_id: UUID, line: RequestLine, now: datetime) -> None:
        """Store a corrected line.

        Raises:
            NotFoundError: No such line in the request.
        """

        values = {name: getattr(line, name) for name in _LINE_FIELDS}
        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(
                update(L).where(L.id == line.id, L.request_id == request_id).values(**values)
            )
            if result.rowcount == 0:
                raise NotFoundError("Línea no encontrada")
            await session.execute(update(Q).where(Q.id == request_id).values(updated_at=now))

    async def set_support(
        self, request_id: UUID, support: SupportFile | None, now: datetime
    ) -> None:
        """Store the request's support, or clear it (``None``).

        Raises:
            NotFoundError: No such request.
        """

        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(
                update(Q)
                .where(Q.id == request_id)
                .values(updated_at=now, **_support_values(support))
            )
            if result.rowcount == 0:
                raise NotFoundError("Solicitud no encontrada")

    async def decide(
        self,
        request_id: UUID,
        status: str,
        actor: str,
        now: datetime,
        note: str | None,
        ledger_ids: Mapping[UUID, UUID],
    ) -> None:
        """Store the decision and, when approved, the history row each line became."""

        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                update(Q)
                .where(Q.id == request_id)
                .values(
                    status=status,
                    decided_by=actor,
                    decided_at=now,
                    decision_note=note,
                    updated_at=now,
                )
            )
            rows = [
                {"id": line_id, "ledger_id": ledger_id} for line_id, ledger_id in ledger_ids.items()
            ]
            for start in range(0, len(rows), _CHUNK):
                await session.execute(update(L), rows[start : start + _CHUNK])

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
        """Keep a workbook's novelties: a new one is inserted, one reported before refreshes
        its description, observation, state, request and last day, and counts once more."""

        unique = {(draft.sku, draft.kind): draft for draft in drafts}
        if not unique:
            return 0
        rows = [
            {
                "id": uuid4(),
                "supplier_code": supplier_code,
                "supplier_name": supplier_name,
                "sku": draft.sku,
                "kind": draft.kind,
                "description": draft.description,
                "observation": draft.observation,
                "item_state": draft.item_state,
                "request_id": request_id,
                "file_name": file_name,
                "row_number": draft.row_number,
                "first_reported_on": day,
                "last_reported_on": day,
                "times_reported": 1,
                "reported_by": actor,
                "created_at": now,
                "updated_at": now,
            }
            for draft in unique.values()
        ]
        async with self.database.session_factory() as session, session.begin():
            for start in range(0, len(rows), _CHUNK):
                statement = pg_insert(N).values(rows[start : start + _CHUNK])
                excluded = statement.excluded
                await session.execute(
                    statement.on_conflict_do_update(
                        constraint="uq_cost_supplier_novelties_supplier_sku_kind",
                        set_={
                            "supplier_name": excluded.supplier_name,
                            "description": func.coalesce(excluded.description, N.description),
                            "observation": excluded.observation,
                            "item_state": excluded.item_state,
                            "request_id": excluded.request_id,
                            "file_name": excluded.file_name,
                            "row_number": excluded.row_number,
                            "last_reported_on": excluded.last_reported_on,
                            "times_reported": N.times_reported + 1,
                            "reported_by": excluded.reported_by,
                            "updated_at": excluded.updated_at,
                        },
                    )
                )
        return len(rows)

    @staticmethod
    def _novelty_conditions(filters: SupplierNoveltyFilters, with_kind: bool = True) -> list:
        conditions = []
        if filters.supplier:
            conditions.append(N.supplier_code == filters.supplier)
        if with_kind and filters.kind:
            conditions.append(N.kind == filters.kind)
        if filters.observation:
            conditions.append(N.observation == filters.observation)
        if filters.since:
            conditions.append(N.last_reported_on >= filters.since)
        if filters.until:
            conditions.append(N.last_reported_on <= filters.until)
        term = (filters.q or "").strip()
        if term:
            like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(
                or_(N.sku.startswith(term, autoescape=True), N.description.ilike(like, escape="\\"))
            )
        return conditions

    async def novelties(
        self, filters: SupplierNoveltyFilters, page: int, size: int
    ) -> SupplierNoveltyPage:
        """A page of the novelties, the last reported first, with the counts by kind."""

        conditions = self._novelty_conditions(filters)
        async with self.database.session_factory() as session:
            total = (
                await session.execute(select(func.count()).select_from(N).where(*conditions))
            ).scalar_one()
            models = await session.scalars(
                select(N)
                .where(*conditions)
                .order_by(N.last_reported_on.desc(), N.supplier_code, N.sku)
                .limit(size)
                .offset((page - 1) * size)
            )
            items = tuple(_novelty(model) for model in models)
            counted = await session.execute(
                select(N.kind, func.count())
                .where(*self._novelty_conditions(filters, with_kind=False))
                .group_by(N.kind)
            )
            counts = {kind: 0 for kind in KINDS} | {kind: int(n) for kind, n in counted.all()}
        return SupplierNoveltyPage(items, int(total), page, size, counts)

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

        conditions = []
        if ids:
            conditions.append(N.id.in_(list(ids)))
        if request_ids:
            conditions.append(N.request_id.in_(list(request_ids)))
        if filters is not None:
            conditions.extend(self._novelty_conditions(filters))
        if kind:
            conditions.append(N.kind == kind)
        if not conditions:
            return []
        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(N).where(*conditions).order_by(N.supplier_code, N.sku).limit(limit)
            )
            return [_novelty(model) for model in models]


__all__ = ["SqlAlchemyIncreaseRepository"]
