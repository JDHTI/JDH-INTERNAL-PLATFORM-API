"""PostgreSQL repository of Nivel de servicio de proveedores.

The status of a line is worked out in SQL at every read, from the copy (the order and entry
dates), the order corrected by hand and the delivery times of the supplier: a change of a
delivery time or a correction shows at once. :func:`delivery_status` says the same in Python.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Date,
    Integer,
    Numeric,
    Text,
    and_,
    case,
    cast,
    delete,
    distinct,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.core.errors import NotFoundError
from app.infrastructure.database import Database
from app.modules.supplier_service_level.domain.entities import (
    DATE_AUTOMATIC,
    DATE_FROM_ORDER,
    DATE_MANUAL,
    DATE_TO_REVIEW,
    DEFAULT_CLASS,
    LATE,
    NO_ENTRY,
    NO_LEAD_TIME,
    NO_REASON_LABEL,
    ON_TIME,
    REFERENCE_FOUND,
    REFERENCE_REVIEW,
    Cuts,
    DashboardGroup,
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
from app.modules.supplier_service_level.domain.ports import (
    FilterChoices,
    LeadTimePage,
    StoreResult,
)
from app.modules.supplier_service_level.infrastructure.models import (
    SupplierSlLeadTimeModel,
    SupplierSlLineMarkModel,
    SupplierSlLineModel,
    SupplierSlMonthModel,
    SupplierSlOrderCorrectionModel,
    SupplierSlOrderModel,
    SupplierSlReasonModel,
)

L = SupplierSlLineModel
M = SupplierSlLineMarkModel
C = SupplierSlOrderCorrectionModel
T = SupplierSlLeadTimeModel
O = SupplierSlOrderModel  # noqa: E741
R = SupplierSlReasonModel
MONTH = SupplierSlMonthModel
RD = aliased(R, name="delay_reason")
RS = aliased(R, name="shortage_reason")
_CHUNK = 1000

_LINE_FIELDS = (
    "order_key",
    "document",
    "co",
    "order_date",
    "fulfilled_at",
    "fulfilled_on",
    "expected_on",
    "warehouse",
    "sku",
    "description",
    "supplier_label",
    "supplier_nit",
    "supplier_name",
    "qty_ordered",
    "qty_received",
    "qty_pending",
    "unit_price",
    "value_ordered",
    "value_pending",
    "reference",
    "reference_status",
    "original_document",
    "original_co",
    "original_date",
    "first_entry_on",
    "last_entry_on",
    "entry_documents",
)

# The order date that counts: the one typed by hand, else the original order the reference
# points to, else the order's own.
EFFECTIVE_DATE = func.coalesce(C.original_date, L.original_date, L.order_date)
DATE_SOURCE = case(
    (C.co.is_not(None), DATE_MANUAL),
    (L.reference_status == REFERENCE_FOUND, DATE_AUTOMATIC),
    (L.reference_status == REFERENCE_REVIEW, DATE_TO_REVIEW),
    else_=DATE_FROM_ORDER,
)
ORIGINAL_DOCUMENT = func.coalesce(C.original_document, L.original_document)
# The day the supplier first delivered the line: what «on time» counts.
ARRIVED = L.first_entry_on
_PENDING = L.qty_pending > 0


def _business_deadline(start: Any, days: Any) -> Any:
    """``start`` + ``days`` working days, Monday to Saturday (:func:`deadline` in Python).

    Each 6 working days are a week; the rest crosses a Sunday when it passes Saturday. A Sunday
    start counts like the Saturday before it.
    """

    dow = cast(func.extract("dow", start), Integer)
    base = case((dow == 0, start - 1), else_=start)
    position = case((dow == 0, 6), else_=dow)
    rest = days % 6
    sunday = case((position + rest > 6, 1), else_=0)
    # No days: the order's own day, even a Sunday.
    return case(
        (days == 0, cast(start, Date)), else_=cast(base + (days // 6) * 7 + rest + sunday, Date)
    )


class _Rules:
    """The SQL of the status of a line, by calendar or working days.

    On time is the first delivery (2026-12-04, «llega a tiempo parcial»): the line's first
    entry by the deadline, even if it brought only part. Whether it came complete («in full»)
    is the quantity pending.
    """

    def __init__(self, business_days: bool) -> None:
        self.deadline = (
            _business_deadline(EFFECTIVE_DATE, T.days)
            if business_days
            else cast(EFFECTIVE_DATE + T.days, Date)
        )
        self.status = case(
            (ARRIVED.is_(None), NO_ENTRY),
            (T.days.is_(None), NO_LEAD_TIME),
            (ARRIVED <= self.deadline, ON_TIME),
            else_=LATE,
        )
        self.is_late = and_(ARRIVED.is_not(None), T.days.is_not(None), ARRIVED > self.deadline)
        self.days_late = case((self.is_late, cast(ARRIVED - self.deadline, Integer)), else_=None)
        late = self.is_late
        self.aggregates = (
            func.count().label("lines"),
            func.count().filter(self.status == ON_TIME).label("on_time"),
            func.count().filter(late).label("late"),
            func.count().filter(ARRIVED.is_(None)).label("no_entry"),
            func.count().filter(ARRIVED.is_not(None), T.days.is_(None)).label("no_lead_time"),
            func.count().filter(_PENDING).label("lines_pending"),
            func.count().filter(late, M.delay_reason_id.is_(None)).label("late_without_reason"),
            func.count()
            .filter(_PENDING, M.shortage_reason_id.is_(None))
            .label("pending_without_reason"),
            func.coalesce(func.sum(L.value_ordered), 0).label("value"),
            func.coalesce(func.sum(L.value_pending), 0).label("value_pending"),
            func.count().filter(DATE_SOURCE == DATE_AUTOMATIC).label("dates_automatic"),
            func.count().filter(DATE_SOURCE == DATE_MANUAL).label("dates_manual"),
            func.count().filter(DATE_SOURCE == DATE_TO_REVIEW).label("dates_to_review"),
        )
        self.line_sorts: dict[str, tuple[Any, ...]] = {
            "fulfilled": (L.fulfilled_on, L.document),
            "order_date": (L.order_date, L.document),
            "effective_date": (EFFECTIVE_DATE, L.document),
            "entry_date": (ARRIVED, L.document),
            "document": (L.co, L.document),
            "co": (L.co, L.fulfilled_on),
            "supplier": (L.supplier_label, L.document),
            "sku": (L.sku, L.document),
            "reference": (L.reference, L.document),
            "qty_pending": (L.qty_pending,),
            "value_pending": (L.value_pending,),
            "value": (L.value_ordered,),
            "days_late": (self.days_late,),
        }
        self.row_columns = (
            L,
            M,
            RD,
            RS,
            EFFECTIVE_DATE.label("effective_date"),
            DATE_SOURCE.label("date_source"),
            ORIGINAL_DOCUMENT.label("original_document_shown"),
            self.deadline.label("deadline"),
            T.days.label("lead_days"),
            T.delivery_type.label("delivery_type"),
            self.status.label("status"),
            self.days_late.label("days_late"),
        )

    def conditions(self, filters: LineFilters, classes: Any = None) -> list[Any]:
        """The filters as SQL; ``classes`` (the ABCD subquery joined) for the class filters."""

        conditions = _period(filters.since, filters.until)
        equal = (
            (L.co, filters.co),
            (L.supplier_nit, filters.supplier),
            (L.document, filters.document),
            (L.sku, filters.sku),
            (self.status, filters.status),
            (M.delay_reason_id, filters.delay_reason_id),
            (M.shortage_reason_id, filters.shortage_reason_id),
        )
        conditions.extend(column == value for column, value in equal if value is not None)
        if filters.delay_without_reason:
            conditions.extend([self.is_late, M.delay_reason_id.is_(None)])
        if filters.shortage_without_reason:
            conditions.extend([_PENDING, M.shortage_reason_id.is_(None)])
        if filters.pending is True:
            conditions.append(_PENDING)
        elif filters.pending is False:
            conditions.append(L.qty_pending <= 0)
        if filters.dates_to_review:
            conditions.append(DATE_SOURCE == DATE_TO_REVIEW)
        if classes is not None:
            if filters.supplier_class:
                conditions.append(classes.supplier_class == filters.supplier_class)
            if filters.item_class:
                conditions.append(classes.item_class == filters.item_class)
        if filters.delay_responsible:
            conditions.extend([self.is_late, RD.responsible == filters.delay_responsible])
        if filters.shortage_responsible:
            conditions.extend([_PENDING, RS.responsible == filters.shortage_responsible])
        if filters.q and filters.q.strip():
            like = _like(filters.q.strip())
            conditions.append(
                or_(
                    L.sku.ilike(like, escape="\\"),
                    L.description.ilike(like, escape="\\"),
                    L.document.ilike(like, escape="\\"),
                    L.reference.ilike(like, escape="\\"),
                )
            )
        return conditions


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _join(statement):
    return (
        statement.outerjoin(M, M.line_key == L.line_key)
        .outerjoin(C, and_(C.co == L.co, C.document == L.document))
        .outerjoin(T, and_(T.co == L.co, T.nit == L.supplier_nit))
        .outerjoin(RD, RD.id == M.delay_reason_id)
        .outerjoin(RS, RS.id == M.shortage_reason_id)
    )


def _period(since: date, until: date) -> list[Any]:
    return [L.voided.is_(False), L.fulfilled_on >= since, L.fulfilled_on <= until]


def _totals(row: Any) -> Totals:
    return Totals(
        lines=int(row.lines or 0),
        on_time=int(row.on_time or 0),
        late=int(row.late or 0),
        no_entry=int(row.no_entry or 0),
        no_lead_time=int(row.no_lead_time or 0),
        lines_pending=int(row.lines_pending or 0),
        late_without_reason=int(row.late_without_reason or 0),
        pending_without_reason=int(row.pending_without_reason or 0),
        value=Decimal(row.value or 0),
        value_pending=Decimal(row.value_pending or 0),
        dates_automatic=int(row.dates_automatic or 0),
        dates_manual=int(row.dates_manual or 0),
        dates_to_review=int(row.dates_to_review or 0),
    )


def _otif_totals(row: Any) -> OtifTotals:
    return OtifTotals(
        orders=int(row.orders or 0),
        admitted=int(row.admitted or 0),
        on_time=int(row.on_time or 0),
        in_full=int(row.in_full or 0),
        otif=int(row.otif or 0),
        lines=int(row.lines or 0),
        lines_pending=int(row.lines_pending or 0),
        lines_on_time=int(row.lines_on_time or 0),
        lines_late=int(row.lines_late or 0),
        qty=Decimal(row.qty or 0),
        qty_pending=Decimal(row.qty_pending or 0),
        value=Decimal(row.value or 0),
        value_pending=Decimal(row.value_pending or 0),
        items=int(row.items or 0),
        suppliers=int(row.suppliers or 0),
    )


def _reason(model: SupplierSlReasonModel | None) -> Reason | None:
    if model is None:
        return None
    return Reason(
        id=model.id,
        kind=model.kind,
        code=model.code,
        name=model.name,
        responsible=model.responsible,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


def _line(model: SupplierSlLineModel) -> PurchaseLine:
    return PurchaseLine(
        line_key=model.line_key,
        updated_at=model.erp_updated_at,
        **{name: getattr(model, name) for name in _LINE_FIELDS},
    )


def _values(line: PurchaseLine, now: datetime) -> dict[str, Any]:
    values = {name: getattr(line, name) for name in _LINE_FIELDS}
    values.update(
        line_key=line.line_key, erp_updated_at=line.updated_at, voided=False, synced_at=now
    )
    return values


def _header(model: SupplierSlOrderModel) -> OrderHeader:
    return OrderHeader(
        co=model.co,
        document=model.document,
        order_date=model.order_date,
        supplier_nit=model.supplier_nit,
        supplier_label=model.supplier_label,
        reference=model.reference,
        status_code=model.status_code,
    )


def _lead_time(model: SupplierSlLeadTimeModel) -> LeadTime:
    return LeadTime(
        co=model.co,
        nit=model.nit,
        supplier_name=model.supplier_name,
        days=model.days,
        delivery_type=model.delivery_type,
        updated_by=model.updated_by,
        updated_at=model.updated_at,
    )


def _row(row: Any) -> LineRow:
    mark: SupplierSlLineMarkModel | None = row[1]
    return LineRow(
        line=_line(row[0]),
        status=row.status,
        effective_date=row.effective_date,
        date_source=row.date_source,
        original_document=row.original_document_shown,
        deadline=row.deadline,
        lead_days=row.lead_days,
        delivery_type=row.delivery_type,
        days_late=row.days_late,
        delay_reason=_reason(row[2]),
        delay_by=None if mark is None else mark.delay_by,
        delay_at=None if mark is None else mark.delay_at,
        shortage_reason=_reason(row[3]),
        shortage_by=None if mark is None else mark.shortage_by,
        shortage_at=None if mark is None else mark.shortage_at,
        note=None if mark is None else mark.note,
        note_by=None if mark is None else mark.note_by,
        note_at=None if mark is None else mark.note_at,
    )


class SqlAlchemySupplierServiceLevelRepository:
    """The copied lines and orders, the reasons, the corrections and the delivery times."""

    def __init__(
        self, database: Database, business_days: bool = True, cuts: Cuts | None = None
    ) -> None:
        """Create the repository.

        Args:
            database (Database): The platform database.
            business_days (bool): The delivery days are working days, Monday to Saturday
                (``False``: calendar days).
            cuts (Cuts | None): The running shares of the ABCD classes (80/95/99).
        """

        self.database = database
        self.business_days = business_days
        self.cuts = cuts or Cuts()
        self.rules = _Rules(business_days)

    # --- reasons ---

    async def reasons(self, kind: str | None, include_inactive: bool = False) -> list[Reason]:
        statement = select(R).order_by(R.kind, R.sort_order, R.name)
        if kind is not None:
            statement = statement.where(R.kind == kind)
        if not include_inactive:
            statement = statement.where(R.is_active.is_(True))
        async with self.database.session_factory() as session:
            return [_reason(model) for model in await session.scalars(statement)]  # type: ignore[misc]

    async def get_reason(self, reason_id: UUID) -> Reason | None:
        async with self.database.session_factory() as session:
            return _reason(await session.get(R, reason_id))

    async def create_reason(self, kind: str, code: str, name: str, responsible: str) -> Reason:
        reason_id = uuid4()
        async with self.database.session_factory() as session, session.begin():
            last = await session.scalar(
                select(func.coalesce(func.max(R.sort_order), 0)).where(R.kind == kind)
            )
            session.add(
                R(
                    id=reason_id,
                    kind=kind,
                    code=code,
                    name=name,
                    responsible=responsible,
                    is_active=True,
                    sort_order=int(last or 0) + 10,
                )
            )
        return await self.get_reason(reason_id)  # type: ignore[return-value]

    async def update_reason(
        self,
        reason_id: UUID,
        *,
        name: str | None,
        code: str | None,
        responsible: str | None,
        is_active: bool | None,
    ) -> Reason:
        """Change the given fields of a reason.

        Raises:
            NotFoundError: No such reason.
        """

        async with self.database.session_factory() as session, session.begin():
            model = await session.get(R, reason_id)
            if model is None:
                raise NotFoundError("Motivo no encontrado")
            if name is not None:
                model.name = name
            if code is not None:
                model.code = code
            if responsible is not None:
                model.responsible = responsible
            if is_active is not None:
                model.is_active = is_active
            model.updated_at = func.now()
        return await self.get_reason(reason_id)  # type: ignore[return-value]

    async def responsibles(self) -> list[str]:
        async with self.database.session_factory() as session:
            rows = await session.scalars(
                select(distinct(R.responsible)).where(R.is_active.is_(True)).order_by(R.responsible)
            )
            return list(rows)

    # --- the copy of the warehouse ---

    async def store_orders(
        self, orders: Sequence[OrderHeader], now: datetime, keep_existing: bool = False
    ) -> int:
        """Upsert order headers; with ``keep_existing`` only the missing ones are added."""

        rows = list(
            {
                (order.co, order.document): {
                    "co": order.co,
                    "document": order.document,
                    "order_date": order.order_date,
                    "supplier_nit": order.supplier_nit,
                    "supplier_label": order.supplier_label,
                    "reference": order.reference,
                    "status_code": order.status_code,
                    "synced_at": now,
                }
                for order in orders
                if order.co and order.document
            }.values()
        )
        async with self.database.session_factory() as session, session.begin():
            for start in range(0, len(rows), _CHUNK):
                statement = pg_insert(O).values(rows[start : start + _CHUNK])
                if keep_existing:
                    await session.execute(statement.on_conflict_do_nothing())
                    continue
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[O.co, O.document],
                        set_={
                            name: statement.excluded[name]
                            for name in (
                                "order_date",
                                "supplier_nit",
                                "supplier_label",
                                "reference",
                                "status_code",
                                "synced_at",
                            )
                        },
                    )
                )
        return len(rows)

    async def orders_by_document(self, documents: Sequence[str]) -> dict[str, list[OrderHeader]]:
        unique = sorted({document for document in documents if document})
        found: dict[str, list[OrderHeader]] = defaultdict(list)
        async with self.database.session_factory() as session:
            for start in range(0, len(unique), _CHUNK):
                models = await session.scalars(
                    select(O).where(O.document.in_(unique[start : start + _CHUNK]))
                )
                for model in models:
                    found[model.document].append(_header(model))
        return dict(found)

    async def order(self, co: str, document: str) -> OrderHeader | None:
        async with self.database.session_factory() as session:
            model = await session.get(O, (co, document))
        return None if model is None else _header(model)

    async def store_lines(
        self, since: date, until: date, lines: Sequence[PurchaseLine], now: datetime
    ) -> StoreResult:
        """Upsert the lines read for the fulfilled days, in one transaction. The days' lines
        not read again go away, or stay voided when the platform added something to them. An
        empty read touches nothing (a warehouse being rebuilt)."""

        if not lines:
            return StoreResult(0, 0, 0)
        rows = [_values(line, now) for line in {line.line_key: line for line in lines}.values()]
        columns = [name for name in rows[0] if name != "line_key"]
        in_days = and_(L.fulfilled_on >= since, L.fulfilled_on <= until, L.synced_at < now)
        marked = select(M.line_key)
        async with self.database.session_factory() as session, session.begin():
            for start in range(0, len(rows), _CHUNK):
                statement = pg_insert(L).values(rows[start : start + _CHUNK])
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[L.line_key],
                        set_={name: statement.excluded[name] for name in columns},
                    )
                )
            removed = await session.execute(delete(L).where(in_days, L.line_key.not_in(marked)))
            voided = await session.execute(
                update(L)
                .where(in_days, L.voided.is_(False), L.line_key.in_(marked))
                .values(voided=True)
            )
        return StoreResult(len(rows), removed.rowcount or 0, voided.rowcount or 0)

    async def data_as_of(self) -> datetime | None:
        async with self.database.session_factory() as session:
            return await session.scalar(select(func.max(L.synced_at)))

    async def loaded_months(self) -> set[date]:
        async with self.database.session_factory() as session:
            return set(await session.scalars(select(MONTH.period)))

    async def mark_month(self, period: date, lines: int, now: datetime) -> None:
        statement = pg_insert(MONTH).values(period=period, lines=lines, loaded_at=now)
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[MONTH.period],
                    set_={"lines": statement.excluded.lines, "loaded_at": now},
                )
            )

    # --- reading ---

    def _filtered(self, columns: Sequence[Any], filters: LineFilters):
        """``select`` of the columns over the lines of the filters (the ABCD classes joined
        when a class narrows them)."""

        statement = _join(select(*columns).select_from(L))
        classes = None
        if filters.supplier_class or filters.item_class:
            statement, classes = self._with_classes(statement, filters.since, filters.until)
        return statement.where(*self.rules.conditions(filters, classes))

    def _with_classes(self, statement, since: date, until: date):
        suppliers = self._ranking(L.supplier_nit, since, until, "supplier_classes")
        items = self._ranking(L.sku, since, until, "item_classes")
        statement = statement.outerjoin(suppliers, suppliers.c.key == L.supplier_nit).outerjoin(
            items, items.c.key == L.sku
        )
        classes = SimpleNamespace(
            supplier_class=func.coalesce(suppliers.c.klass, DEFAULT_CLASS),
            item_class=func.coalesce(items.c.klass, DEFAULT_CLASS),
        )
        return statement, classes

    def _ranking(self, key: Any, since: date, until: date, name: str):
        """Each key (a supplier's NIT, a reference) with its ABCD class: ranked by the value
        ordered in the period, the largest first, by the running share of the total."""

        value = func.sum(L.value_ordered)
        totals = (
            select(key.label("key"), value.label("value"))
            .where(*_period(since, until), key.is_not(None))
            .group_by(key)
            .subquery(f"{name}_value")
        )
        running = func.sum(totals.c.value).over(order_by=(totals.c.value.desc(), totals.c.key))
        share = running / func.nullif(func.sum(totals.c.value).over(), 0)
        cuts = self.cuts
        klass = case(
            (share <= cuts.a, "A"), (share <= cuts.b, "B"), (share <= cuts.c, "C"), else_="D"
        )
        return select(totals.c.key, klass.label("klass")).subquery(name)

    async def page(
        self, filters: LineFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[LineRow], int]:
        order = [
            column.desc().nulls_last() if descending else column.asc().nulls_last()
            for column in self.rules.line_sorts[sort]
        ]
        statement = (
            self._filtered(self.rules.row_columns, filters)
            .order_by(*order, L.line_key)
            .limit(size)
            .offset((page - 1) * size)
        )
        count = self._filtered([func.count()], filters)
        async with self.database.session_factory() as session:
            total = int(await session.scalar(count) or 0)
            rows = (await session.execute(statement)).all()
        return [_row(row) for row in rows], total

    async def totals(self, filters: LineFilters) -> Totals:
        statement = self._filtered(self.rules.aggregates, filters)
        async with self.database.session_factory() as session:
            return _totals((await session.execute(statement)).one())

    # --- dashboard ---

    def _base(self, filters: LineFilters):
        """The lines of the filters with their classes and status, and one row per order with
        whether it was admitted, on time and in full (CTEs)."""

        statement, classes = self._with_classes(
            _join(select().select_from(L)), filters.since, filters.until
        )
        base = (
            statement.add_columns(
                L.co.label("co"),
                L.document.label("document"),
                func.concat(L.co, "/", L.document).label("order_id"),
                L.supplier_nit.label("supplier_nit"),
                L.supplier_name.label("supplier_name"),
                L.supplier_label.label("supplier_label"),
                L.sku.label("sku"),
                L.description.label("description"),
                L.qty_ordered.label("qty_ordered"),
                L.qty_pending.label("qty_pending"),
                L.value_ordered.label("value_ordered"),
                L.value_pending.label("value_pending"),
                ARRIVED.label("arrived"),
                T.days.label("lead_days"),
                self.rules.deadline.label("deadline"),
                self.rules.is_late.label("late"),
                (self.rules.status == ON_TIME).label("line_on_time"),
                M.delay_reason_id.label("delay_reason_id"),
                M.shortage_reason_id.label("shortage_reason_id"),
                RD.name.label("delay_name"),
                RD.responsible.label("delay_responsible"),
                RS.name.label("shortage_name"),
                RS.responsible.label("shortage_responsible"),
                classes.supplier_class.label("supplier_class"),
                classes.item_class.label("item_class"),
            )
            .where(*self.rules.conditions(filters, classes))
            .cte("base")
        )
        orders = (
            select(
                base.c.order_id,
                func.bool_and(base.c.lead_days.is_not(None)).label("admitted"),
                func.coalesce(func.min(base.c.arrived) <= func.min(base.c.deadline), False).label(
                    "on_time"
                ),
                func.bool_and(base.c.qty_pending <= 0).label("in_full"),
            )
            .group_by(base.c.order_id)
            .cte("orders")
        )
        return base, orders

    @staticmethod
    def _otif(base, orders) -> dict[str, Any]:
        order = base.c.order_id
        admitted = orders.c.admitted.is_(True)
        on_time = and_(admitted, orders.c.on_time.is_(True))
        in_full = orders.c.in_full.is_(True)
        return {
            "orders": func.count(distinct(order)),
            "admitted": func.count(distinct(order)).filter(admitted),
            "on_time": func.count(distinct(order)).filter(on_time),
            "in_full": func.count(distinct(order)).filter(in_full),
            "otif": func.count(distinct(order)).filter(on_time, in_full),
            "lines": func.count(),
            "lines_pending": func.count().filter(base.c.qty_pending > 0),
            "lines_on_time": func.count().filter(base.c.line_on_time.is_(True)),
            "lines_late": func.count().filter(base.c.late.is_(True)),
            "qty": func.coalesce(func.sum(base.c.qty_ordered), 0),
            "qty_pending": func.coalesce(func.sum(base.c.qty_pending), 0),
            "value": func.coalesce(func.sum(base.c.value_ordered), 0),
            "value_pending": func.coalesce(func.sum(base.c.value_pending), 0),
            "items": func.count(distinct(base.c.sku)),
            "suppliers": func.count(distinct(base.c.supplier_nit)),
        }

    async def dashboard_totals(self, filters: LineFilters) -> OtifTotals:
        base, orders = self._base(filters)
        measures = self._otif(base, orders)
        statement = select(*(value.label(name) for name, value in measures.items())).select_from(
            base.join(orders, orders.c.order_id == base.c.order_id)
        )
        async with self.database.session_factory() as session:
            return _otif_totals((await session.execute(statement)).one())

    async def dashboard_groups(
        self,
        filters: LineFilters,
        dimension: str,
        sort: str,
        descending: bool,
        limit: int | None,
        offset: int,
    ) -> tuple[list[DashboardGroup], int]:
        base, orders = self._base(filters)
        b = base.c
        reason_name = NO_REASON_LABEL
        # Dimension → (keys, key, name, detail key, detail name, extra columns, condition).
        shapes: dict[str, tuple[Any, ...]] = {
            "co": ((b.co,), b.co, func.max(b.co), None, None, {}, None),
            "supplier": (
                (b.supplier_nit,),
                b.supplier_nit,
                func.max(b.supplier_name),
                None,
                None,
                {"label": func.max(b.supplier_label), "supplier_class": func.max(b.supplier_class)},
                None,
            ),
            "item": (
                (b.sku,),
                b.sku,
                func.max(b.description),
                None,
                None,
                {"item_class": func.max(b.item_class), "label": func.max(b.supplier_label)},
                None,
            ),
            "supplier_item": (
                (b.supplier_nit, b.sku),
                b.supplier_nit,
                func.max(b.supplier_name),
                b.sku,
                func.max(b.description),
                {
                    "label": func.max(b.supplier_label),
                    "supplier_class": func.max(b.supplier_class),
                    "item_class": func.max(b.item_class),
                },
                None,
            ),
            "co_supplier": (
                (b.co, b.supplier_nit),
                b.co,
                func.max(b.co),
                b.supplier_nit,
                func.max(b.supplier_name),
                {"label": func.max(b.supplier_label), "supplier_class": func.max(b.supplier_class)},
                None,
            ),
            "supplier_class": (
                (b.supplier_class,),
                b.supplier_class,
                func.max(b.supplier_class),
                None,
                None,
                {},
                None,
            ),
            "item_class": (
                (b.item_class,),
                b.item_class,
                func.max(b.item_class),
                None,
                None,
                {},
                None,
            ),
            "supplier_item_class": (
                (b.supplier_nit, b.item_class),
                b.supplier_nit,
                func.max(b.supplier_name),
                b.item_class,
                func.max(b.item_class),
                {"label": func.max(b.supplier_label), "supplier_class": func.max(b.supplier_class)},
                None,
            ),
            "delay_reason": (
                (b.delay_reason_id,),
                cast(b.delay_reason_id, Text),
                func.coalesce(func.max(b.delay_name), reason_name),
                None,
                None,
                {"responsible": func.max(b.delay_responsible)},
                b.late.is_(True),
            ),
            "shortage_reason": (
                (b.shortage_reason_id,),
                cast(b.shortage_reason_id, Text),
                func.coalesce(func.max(b.shortage_name), reason_name),
                None,
                None,
                {"responsible": func.max(b.shortage_responsible)},
                b.qty_pending > 0,
            ),
        }
        keys, key, name, detail_key, detail_name, extra, condition = shapes[dimension]
        measures = self._otif(base, orders)
        ratio = {
            "on_time": cast(measures["on_time"], Numeric) / func.nullif(measures["admitted"], 0),
            "in_full": cast(measures["in_full"], Numeric) / func.nullif(measures["orders"], 0),
        }
        measure = {
            "value": measures["value"],
            "value_pending": measures["value_pending"],
            "lines": measures["lines"],
            "orders": measures["orders"],
            "on_time": ratio["on_time"],
            "in_full": ratio["in_full"],
            "otif": ratio["on_time"] * ratio["in_full"],
            "name": name,
            "key": key,
        }[sort]
        ordered = measure.desc().nulls_last() if descending else measure.asc().nulls_last()
        columns = [key.label("key"), name.label("name")]
        if detail_key is not None:
            columns += [detail_key.label("detail_key"), detail_name.label("detail_name")]
        columns += [value.label(label) for label, value in extra.items()]
        columns += [value.label(label) for label, value in measures.items()]
        joined = base.join(orders, orders.c.order_id == base.c.order_id)
        where = [] if condition is None else [condition]
        statement = (
            select(*columns)
            .select_from(joined)
            .where(*where)
            .group_by(*keys)
            .order_by(ordered, *[column.asc().nulls_last() for column in keys])
            .offset(offset)
        )
        if limit is not None:
            statement = statement.limit(limit)
        counted = select(*keys).select_from(joined).where(*where).group_by(*keys).subquery()
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
            total = int(await session.scalar(select(func.count()).select_from(counted)) or 0)
        return [
            DashboardGroup(
                key=None if row.key is None else str(row.key),
                name=None if row.name is None else str(row.name),
                totals=_otif_totals(row),
                detail_key=None
                if detail_key is None or row.detail_key is None
                else str(row.detail_key),
                detail_name=None if detail_key is None else row.detail_name,
                label=getattr(row, "label", None),
                supplier_class=getattr(row, "supplier_class", None),
                item_class=getattr(row, "item_class", None),
                responsible=getattr(row, "responsible", None),
            )
            for row in rows
        ], total

    async def choices(self, since: date, until: date) -> FilterChoices:
        period = _period(since, until)
        async with self.database.session_factory() as session:
            cos = await session.scalars(select(distinct(L.co)).where(*period).order_by(L.co))
            suppliers = await session.execute(
                select(L.supplier_nit, func.max(L.supplier_name), func.max(L.supplier_label))
                .where(*period, L.supplier_nit.is_not(None))
                .group_by(L.supplier_nit)
                .order_by(func.max(L.supplier_name))
            )
            return FilterChoices(
                cos={co: co for co in cos},
                suppliers={row[0]: row[1] or row[2] or row[0] for row in suppliers},
            )

    async def order_groups(
        self, filters: OrderFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[OrderGroup], int]:
        conditions = _period(filters.since, filters.until)
        if filters.co:
            conditions.append(L.co == filters.co)
        if filters.supplier:
            conditions.append(L.supplier_nit == filters.supplier)
        if filters.document and filters.document.strip():
            conditions.append(L.document.ilike(_like(filters.document.strip()), escape="\\"))
        late_lines = func.count().filter(self.rules.is_late)
        without = func.count().filter(self.rules.is_late, M.delay_reason_id.is_(None))
        late_value = func.coalesce(func.sum(L.value_ordered).filter(self.rules.is_late), 0)
        effective = func.min(EFFECTIVE_DATE)
        last_entry = func.max(L.last_entry_on).filter(self.rules.is_late)
        reasons = func.count(distinct(M.delay_reason_id)).filter(self.rules.is_late)
        having = [late_lines > 0]
        if filters.without_reason:
            having.append(without > 0)
        measure = {
            "late_lines": late_lines,
            "late_value": late_value,
            "value": func.coalesce(func.sum(L.value_ordered), 0),
            "order_date": effective,
            "entry_date": last_entry,
            "document": L.document,
            "co": L.co,
            "supplier": func.max(L.supplier_label),
        }[sort]
        ordered = measure.desc().nulls_last() if descending else measure.asc().nulls_last()
        statement = (
            _join(
                select(
                    L.co,
                    L.document,
                    func.max(L.supplier_nit).label("supplier_nit"),
                    func.max(L.supplier_label).label("supplier_label"),
                    func.max(L.supplier_name).label("supplier_name"),
                    func.min(L.order_date).label("order_date"),
                    effective.label("effective_date"),
                    func.count().label("lines"),
                    late_lines.label("late_lines"),
                    without.label("late_without_reason"),
                    func.coalesce(func.sum(L.value_ordered), 0).label("value"),
                    late_value.label("late_value"),
                    func.min(L.first_entry_on).filter(self.rules.is_late).label("first_entry_on"),
                    last_entry.label("last_entry_on"),
                    reasons.label("reasons"),
                    func.max(cast(M.delay_reason_id, Text))
                    .filter(self.rules.is_late)
                    .label("reason_id"),
                ).select_from(L)
            )
            .where(*conditions)
            .group_by(L.co, L.document)
            .having(*having)
            .order_by(ordered, L.co.asc(), L.document.asc())
            .limit(size)
            .offset((page - 1) * size)
        )
        counted = (
            _join(select(L.co, L.document).select_from(L))
            .where(*conditions)
            .group_by(L.co, L.document)
            .having(*having)
            .subquery()
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
            total = int(await session.scalar(select(func.count()).select_from(counted)) or 0)
            ids = {UUID(row.reason_id) for row in rows if row.reason_id}
            reasons_by_id = {}
            if ids:
                reasons_by_id = {
                    model.id: _reason(model)
                    for model in await session.scalars(select(R).where(R.id.in_(ids)))
                }
        groups = []
        for row in rows:
            single = int(row.reasons or 0) == 1 and int(row.late_without_reason or 0) == 0
            groups.append(
                OrderGroup(
                    co=row.co,
                    document=row.document,
                    supplier_nit=row.supplier_nit,
                    supplier_label=row.supplier_label,
                    supplier_name=row.supplier_name,
                    order_date=row.order_date,
                    effective_date=row.effective_date,
                    lines=int(row.lines),
                    late_lines=int(row.late_lines),
                    late_without_reason=int(row.late_without_reason or 0),
                    value=Decimal(row.value or 0),
                    late_value=Decimal(row.late_value or 0),
                    first_entry_on=row.first_entry_on,
                    last_entry_on=row.last_entry_on,
                    reason=reasons_by_id.get(UUID(row.reason_id)) if single else None,
                    mixed_reasons=int(row.reasons or 0) > 0 and not single,
                )
            )
        return groups, total

    # --- what the platform adds ---

    async def lines_by_key(self, keys: Sequence[str]) -> dict[str, LineRow]:
        found: dict[str, LineRow] = {}
        keys = list(keys)
        async with self.database.session_factory() as session:
            for start in range(0, len(keys), _CHUNK):
                statement = _join(select(*self.rules.row_columns).select_from(L)).where(
                    L.line_key.in_(keys[start : start + _CHUNK]), L.voided.is_(False)
                )
                for row in (await session.execute(statement)).all():
                    found[row[0].line_key] = _row(row)
        return found

    async def late_line_keys(self, orders: Sequence[tuple[str, str]]) -> list[str]:
        pairs = sorted(set(orders))
        keys: list[str] = []
        async with self.database.session_factory() as session:
            for start in range(0, len(pairs), _CHUNK):
                statement = (
                    _join(select(L.line_key).select_from(L))
                    .where(
                        tuple_(L.co, L.document).in_(pairs[start : start + _CHUNK]),
                        L.voided.is_(False),
                        self.rules.is_late,
                    )
                    .order_by(L.line_key)
                )
                keys.extend(await session.scalars(statement))
        return keys

    async def set_reasons(
        self, kind: str, keys: Sequence[str], reason_id: UUID | None, actor: str, now: datetime
    ) -> int:
        column, by, at = (
            ("delay_reason_id", "delay_by", "delay_at")
            if kind == "incumplimiento"
            else ("shortage_reason_id", "shortage_by", "shortage_at")
        )
        keys = list(keys)
        values: dict[str, Any] = {
            column: reason_id,
            by: actor if reason_id else None,
            at: now if reason_id else None,
        }
        if kind != "incumplimiento":
            # A person's shortage reason (or taking it away) is never worked out again.
            values["shortage_automatic"] = False
        async with self.database.session_factory() as session, session.begin():
            for start in range(0, len(keys), _CHUNK):
                statement = pg_insert(M).values(
                    [{"line_key": key, **values} for key in keys[start : start + _CHUNK]]
                )
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[M.line_key],
                        set_={name: statement.excluded[name] for name in values},
                    )
                )
            await self._drop_empty_marks(session)
        return len(keys)

    async def set_note(self, key: str, note: str | None, actor: str, now: datetime) -> None:
        values = {
            "note": note,
            "note_by": actor if note else None,
            "note_at": now if note else None,
        }
        async with self.database.session_factory() as session, session.begin():
            statement = pg_insert(M).values(line_key=key, **values)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[M.line_key],
                    set_={name: statement.excluded[name] for name in values},
                )
            )
            await self._drop_empty_marks(session)

    async def refresh_automatic_shortage(
        self, code: str, actor: str, now: datetime
    ) -> tuple[int, int]:
        """The shortage reason ``code`` («AGOTADO») on every kept line with something entered
        and something pending (2026-12-18), worked out again on every run.

        - A line that meets the rule and has no shortage reason, or an automatic one, takes it.
        - A line with the automatic reason that no longer meets the rule loses it.
        - A shortage reason given by a person is never touched; a missing or inactive reason
          gives nothing (the ones given stay).

        Returns:
            tuple[int, int]: Lines that took it, lines that lost it.
        """

        rule = and_(L.voided.is_(False), L.qty_received > 0, _PENDING)
        async with self.database.session_factory() as session, session.begin():
            reason_id = await session.scalar(
                select(R.id).where(R.kind == "faltante", R.code == code, R.is_active.is_(True))
            )
            if reason_id is None:
                return 0, 0
            removed = await session.execute(
                update(M)
                .where(
                    M.shortage_automatic.is_(True),
                    ~select(L.line_key).where(L.line_key == M.line_key, rule).exists(),
                )
                .values(
                    shortage_reason_id=None,
                    shortage_by=None,
                    shortage_at=None,
                    shortage_automatic=False,
                )
                .execution_options(synchronize_session=False)
            )
            chosen = (
                select(
                    L.line_key,
                    literal(reason_id, type_=R.id.type).label("shortage_reason_id"),
                    literal(actor).label("shortage_by"),
                    literal(now, type_=M.shortage_at.type).label("shortage_at"),
                    literal(True).label("shortage_automatic"),
                )
                .outerjoin(M, M.line_key == L.line_key)
                .where(
                    rule,
                    or_(
                        M.line_key.is_(None),
                        M.shortage_reason_id.is_(None),
                        and_(M.shortage_automatic.is_(True), M.shortage_reason_id != reason_id),
                    ),
                )
            )
            columns = ["line_key", "shortage_reason_id", "shortage_by", "shortage_at"]
            statement = pg_insert(M).from_select([*columns, "shortage_automatic"], chosen)
            given = await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[M.line_key],
                    set_={
                        name: statement.excluded[name]
                        for name in (*columns[1:], "shortage_automatic")
                    },
                    # A person's reason given meanwhile is kept.
                    where=or_(M.shortage_reason_id.is_(None), M.shortage_automatic.is_(True)),
                )
            )
            await self._drop_empty_marks(session)
        return given.rowcount or 0, removed.rowcount or 0

    @staticmethod
    async def _drop_empty_marks(session) -> None:
        """A line left with no reason and no observation has nothing of the platform."""

        await session.execute(
            delete(M).where(
                M.delay_reason_id.is_(None), M.shortage_reason_id.is_(None), M.note.is_(None)
            )
        )

    async def set_correction(
        self, co: str, document: str, correction: OrderCorrection | None
    ) -> None:
        async with self.database.session_factory() as session, session.begin():
            if correction is None:
                await session.execute(delete(C).where(C.co == co, C.document == document))
                return
            values = {
                "original_co": correction.original_co,
                "original_document": correction.original_document,
                "original_date": correction.original_date,
                "corrected_by": correction.corrected_by,
                "corrected_at": correction.corrected_at,
            }
            statement = pg_insert(C).values(co=co, document=document, **values)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[C.co, C.document],
                    set_={name: statement.excluded[name] for name in values},
                )
            )

    async def correction(self, co: str, document: str) -> OrderCorrection | None:
        async with self.database.session_factory() as session:
            model = await session.get(C, (co, document))
        if model is None:
            return None
        return OrderCorrection(
            co=model.co,
            document=model.document,
            original_co=model.original_co,
            original_document=model.original_document,
            original_date=model.original_date,
            corrected_by=model.corrected_by,
            corrected_at=model.corrected_at,
        )

    # --- delivery times ---

    async def lead_times(
        self, co: str | None, q: str | None, limit: int, offset: int
    ) -> LeadTimePage:
        conditions: list[Any] = []
        if co:
            conditions.append(T.co == co)
        if q and q.strip():
            like = _like(q.strip())
            conditions.append(
                or_(T.nit.ilike(like, escape="\\"), T.supplier_name.ilike(like, escape="\\"))
            )
        async with self.database.session_factory() as session:
            total = int(
                await session.scalar(select(func.count()).select_from(T).where(*conditions)) or 0
            )
            models = await session.scalars(
                select(T)
                .where(*conditions)
                .order_by(T.co, T.supplier_name, T.nit)
                .limit(limit)
                .offset(offset)
            )
            return LeadTimePage([_lead_time(model) for model in models], total)

    async def save_lead_times(self, items: Sequence[LeadTime], replace: bool) -> int:
        rows = list(
            {
                (item.co, item.nit): {
                    "co": item.co,
                    "nit": item.nit,
                    "supplier_name": item.supplier_name,
                    "days": item.days,
                    "delivery_type": item.delivery_type,
                    "updated_by": item.updated_by,
                    "updated_at": item.updated_at or func.now(),
                }
                for item in items
            }.values()
        )
        async with self.database.session_factory() as session, session.begin():
            if replace:
                await session.execute(delete(T))
            for start in range(0, len(rows), _CHUNK):
                statement = pg_insert(T).values(rows[start : start + _CHUNK])
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[T.co, T.nit],
                        set_={
                            name: statement.excluded[name]
                            for name in (
                                "supplier_name",
                                "days",
                                "delivery_type",
                                "updated_by",
                                "updated_at",
                            )
                        },
                    )
                )
        return len(rows)

    async def delete_lead_time(self, co: str, nit: str) -> bool:
        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(delete(T).where(T.co == co, T.nit == nit))
        return bool(result.rowcount)


__all__ = ["SqlAlchemySupplierServiceLevelRepository"]
