"""PostgreSQL repository of Nivel de servicio: every figure is summed in SQL over the copy."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Text,
    and_,
    cast,
    delete,
    distinct,
    func,
    insert,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.core.errors import NotFoundError
from app.infrastructure.database import Database
from app.modules.service_level.domain.automatic import (
    MTO,
    MTS,
    SUPPLIER_EQUIVALENCES,
    AutomaticCandidate,
    SupplyRun,
    SupplyType,
)
from app.modules.service_level.domain.entities import (
    CUSTOMER,
    DEFAULT_CLASS,
    NO_REASON_LABEL,
    PENDING_DIMENSIONS,
    PRODUCT,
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
from app.modules.service_level.domain.ports import FilterChoices, StoreResult
from app.modules.service_level.domain.reports import ReportJob
from app.modules.service_level.domain.uploads import ReasonUpload
from app.modules.service_level.infrastructure.models import (
    ServiceLevelClassModel,
    ServiceLevelClassRunModel,
    ServiceLevelLineModel,
    ServiceLevelLineReasonModel,
    ServiceLevelMonthModel,
    ServiceLevelReasonModel,
    ServiceLevelReasonUploadModel,
    ServiceLevelReportModel,
    ServiceLevelSupplyRunModel,
    ServiceLevelSupplyTypeModel,
)
from app.modules.supplier_service_level.infrastructure.models import (
    SupplierSlLineMarkModel,
    SupplierSlLineModel,
    SupplierSlReasonModel,
)

L = ServiceLevelLineModel
LR = ServiceLevelLineReasonModel
R = ServiceLevelReasonModel
K = ServiceLevelClassModel
RUN = ServiceLevelClassRunModel
MONTH = ServiceLevelMonthModel
UPLOAD = ServiceLevelReasonUploadModel
REPORT = ServiceLevelReportModel
PC = aliased(K, name="product_class")
CC = aliased(K, name="customer_class")
ST = ServiceLevelSupplyTypeModel
SUPPLY_RUN = ServiceLevelSupplyRunModel
# A product without sales in the C.O. (not in the table) is MTO.
_SUPPLY_TYPE = func.coalesce(ST.supply_type, MTO)
_CHUNK = 1000
_DOCUMENT_CHUNK = 5000
# The temporary table the lines of a read are copied to before the upsert.
_STAGE = "service_level_lines_stage"
_PENDING = L.qty_pending > 0
# Every column the job copies; ``line_key`` is the key.
_LINE_FIELDS = (
    "order_key",
    "document",
    "co",
    "co_name",
    "order_date",
    "fulfilled_on",
    "erp_updated_at",
    "warehouse_code",
    "warehouse_name",
    "sku",
    "description",
    "supplier_code",
    "supplier_name",
    "customer_key",
    "customer_nit",
    "customer_name",
    "customer_branch",
    "seller_key",
    "seller_name",
    "qty_ordered",
    "qty_dispatched",
    "qty_pending",
    "value_ordered",
    "value_pending",
)

_AGGREGATES = (
    func.count(distinct(L.order_key)).label("orders"),
    func.count(distinct(L.order_key)).filter(_PENDING).label("orders_pending"),
    func.count().label("lines"),
    func.count().filter(_PENDING).label("lines_pending"),
    func.coalesce(func.sum(L.qty_ordered), 0).label("qty"),
    func.coalesce(func.sum(L.qty_pending), 0).label("qty_pending"),
    func.coalesce(func.sum(L.value_ordered), 0).label("value"),
    func.coalesce(func.sum(L.value_pending), 0).label("value_pending"),
)

# The period, the KPIs and the series go by the fulfilled day (2026-12-02); the order date is
# shown and sorts too.
_DAY = L.fulfilled_on
_LINE_SORTS: dict[str, tuple[Any, ...]] = {
    "date": (_DAY, L.document),
    "order_date": (L.order_date, L.document),
    "document": (L.document,),
    "co": (L.co, _DAY),
    "sku": (L.sku, _DAY),
    "supplier": (L.supplier_name, _DAY),
    "customer": (L.customer_name, _DAY),
    "seller": (L.seller_name, _DAY),
    "qty_pending": (L.qty_pending,),
    "value_pending": (L.value_pending,),
    "value": (L.value_ordered,),
}

_REASON_KEY = cast(LR.reason_id, Text)
# An item the last ranking did not reach is D (2026-11-30).
_PRODUCT_CLASS = func.coalesce(PC.abcd, DEFAULT_CLASS)
_CUSTOMER_CLASS = func.coalesce(CC.abcd, DEFAULT_CLASS)
# Grouping → (key, name, detail key, detail name). Names come through ``max`` so the key alone
# groups (a supplier renamed mid-period still is one row).
_DIMENSIONS: dict[str, tuple[Any, Any, Any, Any]] = {
    "co": (L.co, func.max(L.co_name), None, None),
    "warehouse": (L.warehouse_code, func.max(L.warehouse_name), None, None),
    "supplier": (L.supplier_code, func.max(L.supplier_name), None, None),
    "seller": (L.seller_key, func.max(L.seller_name), None, None),
    "customer": (L.customer_nit, func.max(L.customer_name), None, None),
    "responsible": (R.responsible, func.coalesce(R.responsible, NO_REASON_LABEL), None, None),
    "reason": (_REASON_KEY, func.coalesce(func.max(R.name), NO_REASON_LABEL), None, None),
    "product": (L.sku, func.max(L.description), None, None),
    "reason_item": (
        _REASON_KEY,
        func.coalesce(func.max(R.name), NO_REASON_LABEL),
        L.sku,
        func.max(L.description),
    ),
    "product_class": (_PRODUCT_CLASS, _PRODUCT_CLASS, None, None),
    "customer_class": (_CUSTOMER_CLASS, _CUSTOMER_CLASS, None, None),
}
# A line with its reason and classes.
_ROW_COLUMNS = (
    L,
    R,
    LR.note,
    LR.assigned_by,
    LR.assigned_at,
    _PRODUCT_CLASS.label("product_class"),
    _CUSTOMER_CLASS.label("customer_class"),
    _SUPPLY_TYPE.label("supply_type"),
    LR.automatic.label("reason_automatic"),
)


# The report's detail, plain values in this order (``EXPORT_COLUMNS`` of the workbook).
_EXPORT = (
    L.co,
    L.co_name,
    L.order_date,
    L.fulfilled_on,
    L.erp_updated_at,
    L.document,
    L.warehouse_code,
    L.supplier_code,
    L.supplier_name,
    L.sku,
    L.description,
    L.qty_ordered,
    L.qty_dispatched,
    L.qty_pending,
    L.value_ordered,
    L.value_pending,
    L.customer_nit,
    L.customer_name,
    L.customer_branch,
    L.seller_name,
    R.name,
    R.responsible,
    LR.note,
    _PRODUCT_CLASS,
    _CUSTOMER_CLASS,
    _SUPPLY_TYPE,
)


def _report(model: ServiceLevelReportModel) -> ReportJob:
    return ReportJob(
        id=model.id,
        since=model.since,
        until=model.until,
        filters=dict(model.filters or {}),
        status=model.status,
        file_name=model.file_name,
        storage_key=model.storage_key,
        lines=model.lines,
        size_bytes=model.size_bytes,
        error=model.error,
        requested_by=model.requested_by,
        created_at=model.created_at,
        finished_at=model.finished_at,
    )


def _upload(model: ServiceLevelReasonUploadModel) -> ReasonUpload:
    return ReasonUpload(
        id=model.id,
        filename=model.filename,
        size_bytes=model.size_bytes,
        apply=model.apply,
        overwrite=model.overwrite,
        status=model.status,
        report=model.report,
        error=model.error,
        uploaded_by=model.uploaded_by,
        created_at=model.created_at,
        finished_at=model.finished_at,
    )


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _join(statement):
    return (
        statement.outerjoin(LR, LR.line_key == L.line_key)
        .outerjoin(R, R.id == LR.reason_id)
        .outerjoin(
            PC,
            and_(PC.kind == PRODUCT, PC.co == func.coalesce(L.co, ""), PC.key == L.sku),
        )
        .outerjoin(CC, and_(CC.kind == CUSTOMER, CC.co == "", CC.key == L.customer_nit))
        .outerjoin(ST, and_(ST.co == func.coalesce(L.co, ""), ST.sku == L.sku))
    )


def _conditions(filters: LineFilters) -> list[Any]:
    conditions: list[Any] = [
        L.voided.is_(False),
        _DAY >= filters.since,
        _DAY <= filters.until,
    ]
    equal = (
        (L.co, filters.co),
        (L.warehouse_code, filters.warehouse),
        (L.supplier_code, filters.supplier),
        (L.seller_key, filters.seller),
        (L.customer_nit, filters.customer),
        (L.sku, filters.sku),
        (R.responsible, filters.responsible),
        (LR.reason_id, filters.reason_id),
        (_PRODUCT_CLASS, filters.product_class),
        (_CUSTOMER_CLASS, filters.customer_class),
        (_SUPPLY_TYPE, filters.supply_type),
    )
    conditions.extend(column == value for column, value in equal if value is not None)
    if filters.without_reason:
        conditions.append(LR.reason_id.is_(None))
    if filters.q and filters.q.strip():
        like = _like(filters.q.strip())
        conditions.append(
            or_(
                L.sku.ilike(like, escape="\\"),
                L.description.ilike(like, escape="\\"),
                L.document.ilike(like, escape="\\"),
            )
        )
    if filters.pending is True:
        conditions.append(_PENDING)
    elif filters.pending is False:
        conditions.append(L.qty_pending <= 0)
    return conditions


def _totals(row: Any) -> Totals:
    return Totals(
        orders=int(row.orders or 0),
        orders_pending=int(row.orders_pending or 0),
        lines=int(row.lines or 0),
        lines_pending=int(row.lines_pending or 0),
        qty=Decimal(row.qty or 0),
        qty_pending=Decimal(row.qty_pending or 0),
        value=Decimal(row.value or 0),
        value_pending=Decimal(row.value_pending or 0),
    )


def _reason(model: ServiceLevelReasonModel | None) -> Reason | None:
    if model is None:
        return None
    return Reason(
        id=model.id,
        code=model.code,
        name=model.name,
        responsible=model.responsible,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


def _line(model: ServiceLevelLineModel) -> OrderLine:
    return OrderLine(
        line_key=model.line_key,
        updated_at=model.erp_updated_at,
        **{name: getattr(model, name) for name in _LINE_FIELDS if name != "erp_updated_at"},
    )


def _values(line: OrderLine, now: datetime) -> dict[str, Any]:
    values = {name: getattr(line, name) for name in _LINE_FIELDS if name != "erp_updated_at"}
    values.update(
        line_key=line.line_key, erp_updated_at=line.updated_at, voided=False, synced_at=now
    )
    return values


def _run(model: ServiceLevelClassRunModel) -> ClassRun:
    return ClassRun(
        id=model.id,
        period_from=model.period_from,
        period_to=model.period_to,
        computed_at=model.computed_at,
        computed_by=model.computed_by,
        counts=dict(model.counts or {}),
    )


class SqlAlchemyServiceLevelRepository:
    """The copied order lines, their reasons, the reasons' catalog and the ABCD classes."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): The platform database.
        """

        self.database = database

    # --- reasons ---

    async def reasons(self, include_inactive: bool = False) -> list[Reason]:
        statement = select(R).order_by(R.sort_order, R.name)
        if not include_inactive:
            statement = statement.where(R.is_active.is_(True))
        async with self.database.session_factory() as session:
            return [_reason(model) for model in await session.scalars(statement)]  # type: ignore[misc]

    async def get_reason(self, reason_id: UUID) -> Reason | None:
        async with self.database.session_factory() as session:
            return _reason(await session.get(R, reason_id))

    async def create_reason(self, code: str, name: str, responsible: str) -> Reason:
        reason_id = uuid4()
        async with self.database.session_factory() as session, session.begin():
            last = await session.scalar(select(func.coalesce(func.max(R.sort_order), 0)))
            session.add(
                R(
                    id=reason_id,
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
        responsible: str | None,
        is_active: bool | None,
    ) -> Reason:
        """Change the given fields of a reason (a new name changes its code too).

        Raises:
            NotFoundError: No such reason.
        """

        async with self.database.session_factory() as session, session.begin():
            model = await session.get(R, reason_id)
            if model is None:
                raise NotFoundError("Motivo no encontrado")
            if name is not None:
                model.name = name
                model.code = "-".join(
                    "".join(c.lower() if c.isalnum() else " " for c in name).split()
                )[:80]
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

    async def store_lines(
        self, since: date, until: date, lines: Sequence[OrderLine], now: datetime
    ) -> StoreResult:
        """Upsert the lines read for the days, in one transaction.

        A month is about 190,000 lines: they go to a temporary table with ``COPY`` and from it
        into the copy with one ``INSERT … ON CONFLICT`` (row by row it took minutes). The days'
        lines not read again go away, or stay voided when they carry a reason. An empty read
        touches nothing (a warehouse being rebuilt).
        """

        if not lines:
            return StoreResult(0, 0, 0)
        rows = [_values(line, now) for line in {line.line_key: line for line in lines}.values()]
        columns = ["line_key", *_LINE_FIELDS, "voided", "synced_at"]
        records = [tuple(row[name] for name in columns) for row in rows]
        listed = ", ".join(columns)
        updates = ", ".join(f"{name} = excluded.{name}" for name in columns[1:])
        in_days = and_(L.order_date >= since, L.order_date <= until, L.synced_at < now)
        with_reason = select(LR.line_key)
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                text(
                    f"CREATE TEMP TABLE {_STAGE} (LIKE {L.__tablename__} INCLUDING DEFAULTS) "
                    "ON COMMIT DROP"
                )
            )
            connection = await session.connection()
            raw = await connection.get_raw_connection()
            await raw.driver_connection.copy_records_to_table(  # type: ignore[union-attr]
                _STAGE, records=records, columns=columns
            )
            await session.execute(
                text(
                    f"INSERT INTO {L.__tablename__} ({listed}) SELECT {listed} FROM {_STAGE} "
                    f"ON CONFLICT (line_key) DO UPDATE SET {updates}"
                )
            )
            removed = await session.execute(
                delete(L).where(in_days, L.line_key.not_in(with_reason))
            )
            voided = await session.execute(
                update(L)
                .where(in_days, L.voided.is_(False), L.line_key.in_(with_reason))
                .values(voided=True)
            )
        return StoreResult(len(rows), removed.rowcount or 0, voided.rowcount or 0)

    async def data_as_of(self) -> datetime | None:
        async with self.database.session_factory() as session:
            return await session.scalar(select(func.max(L.synced_at)))

    # --- reading ---

    async def page(
        self, filters: LineFilters, sort: str, descending: bool, page: int, size: int
    ) -> tuple[list[LineRow], int]:
        conditions = _conditions(filters)
        order = [
            column.desc().nulls_last() if descending else column.asc().nulls_last()
            for column in _LINE_SORTS[sort]
        ]
        statement = (
            _join(select(*_ROW_COLUMNS))
            .where(*conditions)
            .order_by(*order, L.line_key)
            .limit(size)
            .offset((page - 1) * size)
        )
        count = _join(select(func.count()).select_from(L)).where(*conditions)
        async with self.database.session_factory() as session:
            total = int(await session.scalar(count) or 0)
            rows = (await session.execute(statement)).all()
        return [self._row(row) for row in rows], total

    @staticmethod
    def _row(row: Any) -> LineRow:
        return LineRow(
            line=_line(row[0]),
            reason=_reason(row[1]),
            note=row.note,
            reason_by=row.assigned_by,
            reason_at=row.assigned_at,
            product_class=row.product_class,
            customer_class=row.customer_class,
            supply_type=row.supply_type,
            reason_automatic=bool(row.reason_automatic),
        )

    async def totals(self, filters: LineFilters) -> Totals:
        statement = _join(select(*_AGGREGATES).select_from(L)).where(*_conditions(filters))
        async with self.database.session_factory() as session:
            return _totals((await session.execute(statement)).one())

    async def groups(
        self,
        filters: LineFilters,
        dimension: str,
        sort: str,
        descending: bool,
        limit: int | None,
        offset: int,
    ) -> tuple[list[Group], int]:
        key, name, detail_key, detail_name = _DIMENSIONS[dimension]
        conditions = _conditions(filters)
        if dimension in PENDING_DIMENSIONS:
            conditions.append(_PENDING)
        keys = [key] if detail_key is None else [key, detail_key]
        columns = [key.label("key"), name.label("name")]
        if detail_key is not None:
            columns += [detail_key.label("detail_key"), detail_name.label("detail_name")]
        value = func.coalesce(func.sum(L.value_ordered), 0)
        pending = func.coalesce(func.sum(L.value_pending), 0)
        measure = {
            "value": value,
            "value_pending": pending,
            "qty_pending": func.coalesce(func.sum(L.qty_pending), 0),
            "ns_value": 1 - pending / func.nullif(value, 0),
            "name": name,
            "key": key,
        }[sort]
        ordered = measure.desc().nulls_last() if descending else measure.asc().nulls_last()
        statement = (
            _join(select(*columns, *_AGGREGATES).select_from(L))
            .where(*conditions)
            .group_by(*keys)
            .order_by(ordered, *[column.asc().nulls_last() for column in keys])
            .offset(offset)
        )
        if limit is not None:
            statement = statement.limit(limit)
        counted = _join(select(*keys).select_from(L)).where(*conditions).group_by(*keys).subquery()
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
            total = int(await session.scalar(select(func.count()).select_from(counted)) or 0)
        groups = [
            Group(
                key=None if row.key is None else str(row.key),
                name=row.name,
                totals=_totals(row),
                detail_key=getattr(row, "detail_key", None),
                detail_name=getattr(row, "detail_name", None),
            )
            for row in rows
        ]
        return groups, total

    async def export_rows(self, filters: LineFilters, limit: int) -> list[tuple]:
        """Every line of the filter as plain values, for the report (at most ``limit``), by
        fulfilled day, C.O. and document. Columns: :data:`EXPORT_COLUMNS`."""

        statement = (
            _join(select(*_EXPORT).select_from(L))
            .where(*_conditions(filters))
            .order_by(_DAY, L.co, L.document, L.sku)
            .limit(limit)
        )
        async with self.database.session_factory() as session:
            result = await session.execute(statement)
            return [tuple(row) for row in result.all()]

    async def daily(self, filters: LineFilters) -> list[tuple[date, Totals]]:
        statement = (
            _join(select(_DAY.label("day"), *_AGGREGATES).select_from(L))
            .where(*_conditions(filters))
            .group_by(_DAY)
            .order_by(_DAY)
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [(row.day, _totals(row)) for row in rows]

    async def choices(self, since: date, until: date) -> FilterChoices:
        period = (L.voided.is_(False), _DAY >= since, _DAY <= until)

        async def pairs(session, code, name) -> dict[str, str]:
            rows = await session.execute(
                select(code, func.max(name))
                .where(*period, code.is_not(None))
                .group_by(code)
                .order_by(code)
            )
            return {str(row[0]): row[1] or str(row[0]) for row in rows}

        async with self.database.session_factory() as session:
            return FilterChoices(
                cos=await pairs(session, L.co, L.co_name),
                warehouses=await pairs(session, L.warehouse_code, L.warehouse_name),
                suppliers=await pairs(session, L.supplier_code, L.supplier_name),
                sellers=await pairs(session, L.seller_key, L.seller_name),
            )

    # --- reasons of the lines ---

    async def lines_by_key(self, keys: Sequence[str]) -> dict[str, LineRow]:
        statement = _join(select(*_ROW_COLUMNS)).where(
            L.line_key.in_(list(keys)), L.voided.is_(False)
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return {row[0].line_key: self._row(row) for row in rows}

    async def lines_for_documents(self, documents: Sequence[str]) -> list[LineRow]:
        """Every kept line of some order documents (``PV-37152``), in any C.O."""

        unique = sorted(set(documents))
        found: list[LineRow] = []
        async with self.database.session_factory() as session:
            for start in range(0, len(unique), _DOCUMENT_CHUNK):
                statement = _join(select(*_ROW_COLUMNS)).where(
                    L.document.in_(unique[start : start + _DOCUMENT_CHUNK]), L.voided.is_(False)
                )
                found.extend(self._row(row) for row in (await session.execute(statement)).all())
        return found

    async def set_reasons(
        self,
        keys: Sequence[str],
        reason_id: UUID | None,
        note: str | None,
        actor: str,
        now: datetime,
    ) -> int:
        keys = list(keys)
        async with self.database.session_factory() as session, session.begin():
            if reason_id is None:
                removed = 0
                for start in range(0, len(keys), _CHUNK):
                    result = await session.execute(
                        delete(LR).where(LR.line_key.in_(keys[start : start + _CHUNK]))
                    )
                    removed += result.rowcount or 0
                return removed
            for start in range(0, len(keys), _CHUNK):
                statement = pg_insert(LR).values(
                    [
                        {
                            "line_key": key,
                            "reason_id": reason_id,
                            "note": note,
                            "assigned_by": actor,
                            "assigned_at": now,
                            # A person's reason: the rules never change it.
                            "automatic": False,
                        }
                        for key in keys[start : start + _CHUNK]
                    ]
                )
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[LR.line_key],
                        set_={
                            name: statement.excluded[name]
                            for name in (
                                "reason_id",
                                "note",
                                "assigned_by",
                                "assigned_at",
                                "automatic",
                            )
                        },
                    )
                )
        return len(keys)

    # --- automatic reasons and MTS / MTO (2026-12-18) ---

    async def automatic_candidates(
        self, since: date, max_unit_value: Decimal
    ) -> list[AutomaticCandidate]:
        month = func.date_trunc("month", L.fulfilled_on)
        low_value = L.value_ordered <= max_unit_value * func.greatest(L.qty_ordered, 1)
        statement = (
            select(L.line_key, L.co, L.sku, month, low_value, R.code)
            .outerjoin(LR, LR.line_key == L.line_key)
            .outerjoin(R, R.id == LR.reason_id)
            .where(
                L.voided.is_(False),
                _PENDING,
                L.fulfilled_on >= since,
                or_(LR.line_key.is_(None), LR.automatic.is_(True)),
            )
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [
            AutomaticCandidate(
                line_key=row[0],
                co=row[1],
                sku=row[2],
                month=row[3].date() if isinstance(row[3], datetime) else row[3],
                low_value=bool(row[4]),
                current=row[5],
            )
            for row in rows
        ]

    async def supplier_reason_codes(self, since: date) -> dict[tuple[str, str, date], set[str]]:
        SL = SupplierSlLineModel
        SM = SupplierSlLineMarkModel
        SR = SupplierSlReasonModel
        codes = [supplier for supplier, _ in SUPPLIER_EQUIVALENCES]
        month = func.date_trunc("month", SL.fulfilled_on)
        statement = (
            select(SL.co, SL.sku, month, SR.code)
            .distinct()
            .join(SM, SM.line_key == SL.line_key)
            .join(SR, or_(SR.id == SM.delay_reason_id, SR.id == SM.shortage_reason_id))
            .where(SL.voided.is_(False), SL.fulfilled_on >= since, SR.code.in_(codes))
        )
        found: dict[tuple[str, str, date], set[str]] = {}
        async with self.database.session_factory() as session:
            for co, sku, day, code in (await session.execute(statement)).all():
                first = day.date() if isinstance(day, datetime) else day
                found.setdefault((co, sku, first), set()).add(code)
        return found

    async def apply_automatic(
        self, changes: Mapping[str, tuple[str, str] | None], now: datetime
    ) -> None:
        removed = [key for key, change in changes.items() if change is None]
        given: dict[tuple[str, str], list[str]] = {}
        for key, change in changes.items():
            if change is not None:
                given.setdefault(change, []).append(key)
        async with self.database.session_factory() as session, session.begin():
            for start in range(0, len(removed), _CHUNK):
                await session.execute(
                    delete(LR).where(
                        LR.line_key.in_(removed[start : start + _CHUNK]),
                        LR.automatic.is_(True),
                    )
                )
            ids = dict(
                (await session.execute(select(R.code, R.id).where(R.is_active.is_(True)))).all()
            )
            for (code, actor), keys in given.items():
                reason_id = ids.get(code)
                if reason_id is None:
                    continue
                for start in range(0, len(keys), _CHUNK):
                    statement = pg_insert(LR).values(
                        [
                            {
                                "line_key": key,
                                "reason_id": reason_id,
                                "note": None,
                                "assigned_by": actor,
                                "assigned_at": now,
                                "automatic": True,
                            }
                            for key in keys[start : start + _CHUNK]
                        ]
                    )
                    await session.execute(
                        statement.on_conflict_do_update(
                            index_elements=[LR.line_key],
                            set_={
                                name: statement.excluded[name]
                                for name in ("reason_id", "note", "assigned_by", "assigned_at")
                            },
                            # A person's reason given meanwhile is kept.
                            where=LR.automatic.is_(True),
                        )
                    )

    async def made_to_stock(self) -> set[tuple[str, str]]:
        async with self.database.session_factory() as session:
            rows = (await session.execute(select(ST.co, ST.sku).where(ST.supply_type == MTS))).all()
        return {(row[0], row[1]) for row in rows}

    async def replace_supply_types(self, items: Sequence[SupplyType], run: SupplyRun) -> None:
        rows = [
            {
                "co": item.co,
                "sku": item.sku,
                "supply_type": item.supply_type,
                "months_with_sales": item.months_with_sales,
                "by_description": item.by_description,
            }
            for item in items
        ]
        async with self.database.session_factory() as session, session.begin():
            await session.execute(delete(ST))
            for start in range(0, len(rows), _CHUNK):
                await session.execute(insert(ST), rows[start : start + _CHUNK])
            session.add(
                SUPPLY_RUN(
                    id=run.id,
                    period_from=run.period_from,
                    period_to=run.period_to,
                    computed_at=run.computed_at,
                    computed_by=run.computed_by,
                    counts=dict(run.counts),
                )
            )

    async def latest_supply_run(self) -> SupplyRun | None:
        async with self.database.session_factory() as session:
            model = await session.scalar(
                select(SUPPLY_RUN).order_by(SUPPLY_RUN.computed_at.desc()).limit(1)
            )
        if model is None:
            return None
        return SupplyRun(
            id=model.id,
            period_from=model.period_from,
            period_to=model.period_to,
            computed_at=model.computed_at,
            computed_by=model.computed_by,
            counts=dict(model.counts or {}),
        )

    # --- ABCD ---

    async def class_values(self, kind: str, since: date, until: date) -> list[ClassValue]:
        period = (L.voided.is_(False), _DAY >= since, _DAY <= until)
        value = func.sum(L.value_ordered)
        if kind == PRODUCT:
            co = func.coalesce(L.co, "")
            statement = select(co, L.sku, value).where(*period).group_by(co, L.sku)
        else:
            statement = (
                select(L.customer_nit, value)
                .where(*period, L.customer_nit.is_not(None))
                .group_by(L.customer_nit)
            )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        if kind == PRODUCT:
            return [ClassValue(row[0], row[1], Decimal(row[2] or 0)) for row in rows]
        return [ClassValue("", row[0], Decimal(row[1] or 0)) for row in rows]

    async def replace_classes(
        self, classes: Mapping[str, Sequence[Classified]], run: ClassRun
    ) -> None:
        rows = [
            {
                "kind": kind,
                "co": item.co,
                "key": item.key,
                "value": item.value,
                "share": round(item.share, 12),
                "cumulative": round(item.cumulative, 12),
                "abcd": item.klass,
            }
            for kind, items in classes.items()
            for item in items
        ]
        async with self.database.session_factory() as session, session.begin():
            await session.execute(delete(K))
            for start in range(0, len(rows), _CHUNK):
                await session.execute(insert(K), rows[start : start + _CHUNK])
            session.add(
                RUN(
                    id=run.id,
                    period_from=run.period_from,
                    period_to=run.period_to,
                    computed_at=run.computed_at,
                    computed_by=run.computed_by,
                    counts=run.counts,
                )
            )

    async def latest_class_run(self) -> ClassRun | None:
        async with self.database.session_factory() as session:
            model = await session.scalar(select(RUN).order_by(RUN.computed_at.desc()).limit(1))
        return None if model is None else _run(model)

    async def pareto_items(self, filters: LineFilters, kind: str) -> list[tuple[str, Decimal]]:
        """The class and the requested value of every item of the filter: each product in each
        C.O., or each customer's NIT."""

        if kind == PRODUCT:
            keys: list[Any] = [func.coalesce(L.co, ""), L.sku]
            klass = func.max(_PRODUCT_CLASS)
        else:
            keys = [func.coalesce(L.customer_nit, "")]
            klass = func.max(_CUSTOMER_CLASS)
        statement = (
            _join(select(klass, func.coalesce(func.sum(L.value_ordered), 0)).select_from(L))
            .where(*_conditions(filters))
            .group_by(*keys)
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [(row[0], Decimal(row[1])) for row in rows]

    # --- the whole months copied ---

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

    # --- uploads of the area's workbook ---

    async def create_upload(self, upload: ReasonUpload) -> None:
        async with self.database.session_factory() as session, session.begin():
            session.add(
                UPLOAD(
                    id=upload.id,
                    filename=upload.filename,
                    size_bytes=upload.size_bytes,
                    apply=upload.apply,
                    overwrite=upload.overwrite,
                    status=upload.status,
                    report=None,
                    error=None,
                    uploaded_by=upload.uploaded_by,
                    created_at=upload.created_at,
                )
            )

    async def finish_upload(
        self,
        upload_id: UUID,
        status: str,
        report: Mapping[str, Any] | None,
        error: str | None,
        now: datetime,
    ) -> None:
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                update(UPLOAD)
                .where(UPLOAD.id == upload_id)
                .values(status=status, report=report, error=error, finished_at=now)
            )

    # --- Excel reports ---

    async def create_report(self, report: ReportJob) -> None:
        async with self.database.session_factory() as session, session.begin():
            session.add(
                REPORT(
                    id=report.id,
                    since=report.since,
                    until=report.until,
                    filters=report.filters,
                    status=report.status,
                    requested_by=report.requested_by,
                    created_at=report.created_at,
                )
            )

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
    ) -> None:
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                update(REPORT)
                .where(REPORT.id == report_id)
                .values(
                    status=status,
                    file_name=file_name,
                    storage_key=storage_key,
                    lines=lines,
                    size_bytes=size_bytes,
                    error=error,
                    finished_at=now,
                )
            )

    async def get_report(self, report_id: UUID) -> ReportJob | None:
        async with self.database.session_factory() as session:
            model = await session.get(REPORT, report_id)
        return None if model is None else _report(model)

    async def reports(self, requested_by: str, limit: int) -> list[ReportJob]:
        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(REPORT)
                .where(REPORT.requested_by == requested_by)
                .order_by(REPORT.created_at.desc())
                .limit(limit)
            )
            return [_report(model) for model in models]

    async def drop_reports(self, before: datetime) -> list[str]:
        """Forget the reports asked before ``before``; returns the files to delete."""

        async with self.database.session_factory() as session, session.begin():
            result = await session.execute(
                delete(REPORT).where(REPORT.created_at < before).returning(REPORT.storage_key)
            )
            return [key for key in result.scalars() if key]

    async def get_upload(self, upload_id: UUID) -> ReasonUpload | None:
        async with self.database.session_factory() as session:
            model = await session.get(UPLOAD, upload_id)
        return None if model is None else _upload(model)

    async def uploads(self, limit: int) -> list[ReasonUpload]:
        async with self.database.session_factory() as session:
            models = await session.scalars(
                select(UPLOAD).order_by(UPLOAD.created_at.desc()).limit(limit)
            )
            return [_upload(model) for model in models]


__all__ = ["SqlAlchemyServiceLevelRepository"]
