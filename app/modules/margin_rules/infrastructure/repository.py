"""PostgreSQL repository of Ajuste de márgenes: rules, history and the products' margins."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import bindparam, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.commercial_masters.domain.margins import normalize
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    ProductModel,
)
from app.modules.margin_rules.domain.entities import (
    PRODUCT_FIELDS,
    MarginException,
    ProductKey,
    ProductMarginRow,
    ResolvedMargins,
    RuleChange,
    SupplierMargin,
)
from app.modules.margin_rules.infrastructure.models import (
    MarginExceptionModel,
    MarginRuleChangeModel,
    MarginRuleStateModel,
    SupplierMarginModel,
)

_DUPLICATE = "Ya hay una excepción activa con el mismo proveedor, tipo, valor y canal: edítala"
_CHUNK = 1000
# ``margin_source`` of the margins the rules wrote.
RULE_SOURCE = "regla"
_LOCK = text("SELECT pg_advisory_lock(hashtext('margin_rules:recompute'))")
_UNLOCK = text("SELECT pg_advisory_unlock(hashtext('margin_rules:recompute'))")


def _supplier(model: SupplierMarginModel) -> SupplierMargin:
    return SupplierMargin(
        supplier_code=model.supplier_code,
        supplier_name=model.supplier_name,
        food=model.margin_food,
        mayoristas=model.margin_wholesale,
        masivo_food=model.margin_mass_food,
        market=model.margin_market,
        note=model.note,
        updated_by=model.updated_by,
        updated_at=model.updated_at,
    )


def _exception(model: MarginExceptionModel) -> MarginException:
    return MarginException(
        id=model.id,
        supplier_code=model.supplier_code,
        scope=model.scope,
        value=model.value,
        channel=model.channel,
        margin=Decimal(model.margin),
        note=model.note,
        is_active=model.is_active,
        created_by=model.created_by,
        created_at=model.created_at,
        updated_by=model.updated_by,
        updated_at=model.updated_at,
    )


def _change_model(change: RuleChange) -> MarginRuleChangeModel:
    return MarginRuleChangeModel(
        id=change.id,
        entity=change.entity,
        ref=change.ref,
        before=change.before,
        after=change.after,
        actor=change.actor,
        at=change.at,
    )


def _change(model: MarginRuleChangeModel) -> RuleChange:
    return RuleChange(
        id=model.id,
        entity=model.entity,
        ref=model.ref,
        before=model.before,
        after=model.after,
        actor=model.actor,
        at=model.at,
    )


class SqlAlchemyMarginRulesRepository:
    """Supplier margins, exceptions, their history and the products' margin columns."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared database resource.
        """

        self.database = database

    async def suppliers(self) -> list[SupplierMargin]:
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(SupplierMarginModel).order_by(SupplierMarginModel.supplier_code)
                )
            ).all()
        return [_supplier(row) for row in rows]

    async def save_suppliers(
        self, rows: Sequence[SupplierMargin], changes: Sequence[RuleChange]
    ) -> None:
        async with self.database.session_factory() as session, session.begin():
            for item in rows:
                values = {
                    "supplier_name": item.supplier_name,
                    "margin_food": item.food,
                    "margin_wholesale": item.mayoristas,
                    "margin_mass_food": item.masivo_food,
                    "margin_market": item.market,
                    "note": item.note,
                    "updated_by": item.updated_by,
                    "updated_at": item.updated_at,
                }
                statement = insert(SupplierMarginModel).values(
                    supplier_code=item.supplier_code, **values
                )
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[SupplierMarginModel.supplier_code], set_=values
                    )
                )
            session.add_all([_change_model(change) for change in changes])

    async def exceptions(self) -> list[MarginException]:
        async with self.database.session_factory() as session:
            rows = (await session.scalars(select(MarginExceptionModel))).all()
        return [_exception(row) for row in rows]

    async def get_exception(self, exception_id: UUID) -> MarginException | None:
        async with self.database.session_factory() as session:
            row = await session.get(MarginExceptionModel, exception_id)
        return _exception(row) if row is not None else None

    async def save_exception(
        self, exception: MarginException, change: RuleChange
    ) -> MarginException:
        await self.save_exceptions([(exception, change)])
        return exception

    async def save_exceptions(self, rows: Sequence[tuple[MarginException, RuleChange]]) -> None:
        if not rows:
            return
        try:
            async with self.database.session_factory() as session, session.begin():
                found = await session.scalars(
                    select(MarginExceptionModel).where(
                        MarginExceptionModel.id.in_([exception.id for exception, _ in rows])
                    )
                )
                stored = {model.id: model for model in found}
                for exception, change in rows:
                    model = stored.get(exception.id)
                    if model is None:
                        model = MarginExceptionModel(id=exception.id)
                        session.add(model)
                    model.supplier_code = exception.supplier_code
                    model.scope = exception.scope
                    model.value = exception.value
                    model.value_key = normalize(exception.value)
                    model.channel = exception.channel
                    model.margin = exception.margin
                    model.note = exception.note
                    model.is_active = exception.is_active
                    model.created_by = exception.created_by
                    model.created_at = exception.created_at
                    model.updated_by = exception.updated_by
                    model.updated_at = exception.updated_at
                    session.add(_change_model(change))
        except IntegrityError as exc:
            raise ConflictError(_DUPLICATE) from exc

    async def product_rows(self) -> list[ProductMarginRow]:
        columns = [
            ProductModel.sku,
            ProductModel.commercial_supplier_code,
            ProductModel.category,
            ProductModel.subcategory,
            ProductModel.product_group,
            ProductModel.is_active,
            ProductModel.margin_rules,
            *(getattr(ProductModel, name) for name in PRODUCT_FIELDS),
        ]
        async with self.database.session_factory() as session:
            rows = (await session.execute(select(*columns))).all()
        result = []
        for row in rows:
            code = (row.commercial_supplier_code or "").strip() or None
            result.append(
                ProductMarginRow(
                    key=ProductKey(row.sku, code, row.category, row.subcategory, row.product_group),
                    is_active=row.is_active,
                    values={name: getattr(row, name) for name in PRODUCT_FIELDS},
                    rules=row.margin_rules,
                )
            )
        return result

    async def supplier_names(self) -> dict[str, str]:
        async with self.database.session_factory() as session:
            rows = (
                await session.execute(
                    select(CommercialSupplierModel.code, CommercialSupplierModel.name)
                )
            ).all()
        return {row.code.strip(): row.name for row in rows}

    async def write_margins(
        self, rows: Sequence[tuple[str, ResolvedMargins]], actor: str, at: datetime
    ) -> int:
        if not rows:
            return 0
        table = ProductModel.__table__
        values = {name: bindparam(f"v_{name}") for name in PRODUCT_FIELDS}
        statement = (
            update(table)
            .where(table.c.sku == bindparam("b_sku"))
            .values(
                **values,
                margin_rules=bindparam("v_rules", type_=table.c.margin_rules.type),
                margin_source=RULE_SOURCE,
                margin_updated_by=actor,
                margin_updated_at=at,
            )
        )
        payload = [
            {
                "b_sku": sku,
                "v_rules": resolved.rules,
                **{f"v_{name}": resolved.values[name] for name in PRODUCT_FIELDS},
            }
            for sku, resolved in rows
        ]
        async with self.database.session_factory() as session:
            for start in range(0, len(payload), _CHUNK):
                await session.execute(statement, payload[start : start + _CHUNK])
            await session.commit()
        return len(rows)

    async def log(self, change: RuleChange) -> None:
        async with self.database.session_factory() as session, session.begin():
            session.add(_change_model(change))

    @asynccontextmanager
    async def exclusive(self) -> AsyncIterator[None]:
        """A session-level advisory lock on its own connection: it serializes the recomputes
        of the API and of the jobs worker while the reads and writes use other sessions."""

        async with self.database.engine.connect() as connection:
            await connection.execute(_LOCK)
            await connection.commit()
            try:
                yield
            finally:
                await connection.execute(_UNLOCK)
                await connection.commit()

    async def is_live(self) -> bool:
        async with self.database.session_factory() as session:
            state = await session.get(MarginRuleStateModel, 1)
        return bool(state and state.is_live)

    async def set_live(self, change: RuleChange) -> None:
        async with self.database.session_factory() as session, session.begin():
            statement = insert(MarginRuleStateModel).values(
                id=1, is_live=True, updated_by=change.actor, updated_at=change.at
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[MarginRuleStateModel.id],
                    set_={"is_live": True, "updated_by": change.actor, "updated_at": change.at},
                )
            )
            session.add(_change_model(change))

    async def delete_supplier(self, supplier_code: str, change: RuleChange) -> None:
        async with self.database.session_factory() as session, session.begin():
            await session.execute(
                delete(SupplierMarginModel).where(
                    SupplierMarginModel.supplier_code == supplier_code
                )
            )
            session.add(_change_model(change))

    async def changes(self, limit: int = 50) -> list[RuleChange]:
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(MarginRuleChangeModel)
                    .order_by(MarginRuleChangeModel.at.desc())
                    .limit(limit)
                )
            ).all()
        return [_change(row) for row in rows]
