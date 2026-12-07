"""The copy of the sales of Ventas y márgenes and the view's queries over it.

The product filters and groups read the products master the platform already copies
(``products``, ``commercial_suppliers``), joined by ``producto_key``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, delete, func, insert, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.infrastructure.database import Database
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    ProductModel,
)
from app.modules.sales.domain.entities import (
    BY_CATEGORY,
    BY_CHANNEL,
    BY_CO,
    BY_LINE,
    BY_MANUFACTURER,
    BY_REFERENCE,
    BY_SUBCATEGORY,
    BY_SUPPLIER,
    BY_WAREHOUSE,
    GRAIN_DAY,
    GRAIN_YEAR,
    ZERO,
    DailySale,
    GroupRow,
    MonthLoad,
    PeriodRow,
    SalesFilters,
    SalesWarehouse,
    Totals,
    month_end,
)
from app.modules.sales.infrastructure.models import (
    SalesCenterModel,
    SalesDailyLoadModel,
    SalesDailyModel,
    SalesWarehouseModel,
)

D = SalesDailyModel
L = SalesDailyLoadModel
W = SalesWarehouseModel
C = SalesCenterModel
P = ProductModel
S = CommercialSupplierModel
_CHUNK = 5000
_FORMATS = {GRAIN_DAY: "YYYY-MM-DD", GRAIN_YEAR: "YYYY"}

_SALES = func.coalesce(func.sum(D.sales), 0)
_COST = func.coalesce(func.sum(D.cost), 0)
_QTY = func.coalesce(func.sum(D.qty), 0)
_LINES = func.coalesce(func.sum(D.lines), 0)
_MARGIN = _SALES - _COST


def _decimal(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _totals(row: Any) -> Totals:
    return Totals(
        sales=_decimal(row.sales),
        cost=_decimal(row.cost),
        qty=_decimal(row.qty),
        lines=int(row.lines or 0),
    )


def _measures() -> list:
    return [
        _SALES.label("sales"),
        _COST.label("cost"),
        _QTY.label("qty"),
        _LINES.label("lines"),
    ]


def _needs_products(filters: SalesFilters, by: str | None = None) -> bool:
    product_filters = (
        filters.category,
        filters.subcategory,
        filters.line,
        filters.manufacturer,
        filters.supplier,
        filters.reference,
    )
    dimensions = (
        BY_CATEGORY,
        BY_SUBCATEGORY,
        BY_LINE,
        BY_MANUFACTURER,
        BY_SUPPLIER,
        BY_REFERENCE,
    )
    return any(value is not None for value in product_filters) or by in dimensions


def _filtered(statement: Select, filters: SalesFilters, by: str | None = None) -> Select:
    """The statement over ``sales_daily`` narrowed by the filters (products joined if used)."""

    if _needs_products(filters, by):
        statement = statement.select_from(D).outerjoin(P, P.producto_key == D.product_key)
    conditions = [D.day.between(filters.since, filters.until)]
    if not filters.include_discounts:
        conditions.append(D.discount.is_(False))
    if filters.co is not None:
        conditions.append(D.co == filters.co)
    if filters.segments or filters.warehouses:
        chosen = select(W.code).where(W.segment.in_(filters.segments))
        conditions.append(or_(D.warehouse.in_(chosen), D.warehouse.in_(list(filters.warehouses))))
    if filters.channel is not None:
        conditions.append(D.channel == filters.channel)
    for column, value in (
        (P.category, filters.category),
        (P.subcategory, filters.subcategory),
        (P.product_line, filters.line),
        (P.manufacturer, filters.manufacturer),
        (P.commercial_supplier_code, filters.supplier),
        (P.sku, filters.reference),
    ):
        if value is not None:
            conditions.append(column == value)
    return statement.where(*conditions)


class SqlAlchemySalesRepository:
    """``sales_daily`` and its references."""

    def __init__(self, database: Database) -> None:
        self.database = database

    # --- the copy ---

    async def replace_month(
        self, month: date, rows: Sequence[DailySale], now: datetime
    ) -> MonthLoad:
        values = [
            {
                "day": row.day,
                "co": row.co,
                "warehouse": row.warehouse,
                "product_key": row.product_key,
                "channel": row.channel,
                "discount": row.discount,
                "sales": row.sales,
                "cost": row.cost,
                "qty": row.qty,
                "lines": row.lines,
            }
            for row in rows
        ]
        load = MonthLoad(
            month=month,
            rows=len(values),
            sales=sum((row.sales for row in rows if not row.discount), ZERO),
            cost=sum((row.cost for row in rows if not row.discount), ZERO),
            loaded_at=now,
        )
        async with self.database.session_factory() as session, session.begin():
            await session.execute(delete(D).where(D.day.between(month, month_end(month))))
            for start in range(0, len(values), _CHUNK):
                await session.execute(insert(D), values[start : start + _CHUNK])
            statement = pg_insert(L).values(
                month=month,
                rows=load.rows,
                sales=load.sales,
                cost=load.cost,
                loaded_at=now,
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[L.month],
                    set_={
                        "rows": statement.excluded.rows,
                        "sales": statement.excluded.sales,
                        "cost": statement.excluded.cost,
                        "loaded_at": statement.excluded.loaded_at,
                    },
                )
            )
        return load

    async def replace_references(
        self, warehouses: Sequence[SalesWarehouse], centers: Sequence[tuple[str, str]]
    ) -> None:
        async with self.database.session_factory() as session, session.begin():
            await session.execute(delete(W))
            if warehouses:
                await session.execute(
                    insert(W),
                    [
                        {
                            "code": item.code,
                            "name": item.name,
                            "co": item.co,
                            "segment": item.segment,
                        }
                        for item in {item.code: item for item in warehouses}.values()
                    ],
                )
            await session.execute(delete(C))
            if centers:
                await session.execute(
                    insert(C),
                    [{"code": code, "name": name} for code, name in dict(centers).items()],
                )

    async def loads(self) -> list[MonthLoad]:
        async with self.database.session_factory() as session:
            models = await session.scalars(select(L).order_by(L.month))
            return [
                MonthLoad(
                    month=model.month,
                    rows=model.rows,
                    sales=model.sales,
                    cost=model.cost,
                    loaded_at=model.loaded_at,
                )
                for model in models
            ]

    # --- the view ---

    async def totals(self, filters: SalesFilters) -> Totals:
        statement = _filtered(select(*_measures()), filters)
        async with self.database.session_factory() as session:
            return _totals((await session.execute(statement)).one())

    async def periods(self, filters: SalesFilters, grain: str) -> list[PeriodRow]:
        key = func.to_char(D.day, _FORMATS.get(grain, "YYYY-MM")).label("period")
        statement = _filtered(select(key, *_measures()), filters).group_by(key).order_by(key)
        async with self.database.session_factory() as session:
            rows = (await session.execute(statement)).all()
        return [PeriodRow(row.period, _totals(row)) for row in rows]

    async def groups(
        self, filters: SalesFilters, by: str, sort: str, descending: bool, limit: int, offset: int
    ) -> tuple[list[GroupRow], int]:
        name: Any = literal(None)
        extra: list = []
        if by == BY_CO:
            key = D.co
            name = func.max(C.name)
        elif by == BY_WAREHOUSE:
            key = D.warehouse
            name = func.max(W.name)
            extra = [func.max(W.co).label("w_co"), func.max(W.segment).label("w_segment")]
        elif by == BY_CHANNEL:
            key = D.channel
        elif by == BY_SUPPLIER:
            key = P.commercial_supplier_code
            name = func.max(S.name)
        elif by == BY_REFERENCE:
            key = P.sku
            name = func.max(P.description)
        else:
            key = {
                BY_CATEGORY: P.category,
                BY_SUBCATEGORY: P.subcategory,
                BY_LINE: P.product_line,
                BY_MANUFACTURER: P.manufacturer,
            }[by]
        statement = select(key.label("key"), name.label("name"), *extra, *_measures())
        statement = _filtered(statement, filters, by)
        if by == BY_CO:
            statement = statement.outerjoin(C, C.code == D.co)
        elif by == BY_WAREHOUSE:
            statement = statement.outerjoin(W, W.code == D.warehouse)
        elif by == BY_SUPPLIER:
            statement = statement.outerjoin(S, S.code == P.commercial_supplier_code)
        statement = statement.group_by(key)
        margin_pct = _MARGIN / func.nullif(_SALES, 0)
        order = {
            "sales": _SALES,
            "cost": _COST,
            "margin": _MARGIN,
            "margin_pct": margin_pct,
            "qty": _QTY,
            "key": key,
        }[sort]
        ordering = order.desc().nulls_last() if descending else order.asc().nulls_last()
        counted = select(func.count()).select_from(statement.subquery())
        page = statement.order_by(ordering, key).limit(limit).offset(offset)
        async with self.database.session_factory() as session:
            total = int((await session.execute(counted)).scalar_one())
            rows = (await session.execute(page)).all()
        found = []
        for row in rows:
            code = None if row.key in (None, "") else str(row.key)
            label = row.name or (code if by not in (BY_CO, BY_WAREHOUSE) else None)
            found.append(
                GroupRow(
                    key=code,
                    name=label or code,
                    totals=_totals(row),
                    co=getattr(row, "w_co", None) if by == BY_WAREHOUSE else None,
                    segment=getattr(row, "w_segment", None) if by == BY_WAREHOUSE else None,
                )
            )
        return found, total


__all__ = ["SqlAlchemySalesRepository"]
