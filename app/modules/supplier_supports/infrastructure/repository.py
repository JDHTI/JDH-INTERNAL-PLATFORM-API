"""PostgreSQL repository for supplier supports."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.errors import ConflictError, NotFoundError
from app.infrastructure.database import Database
from app.modules.commercial_masters.domain.margins import (
    MARGIN_FIELDS,
    branches_margin_field,
    majority,
)
from app.modules.commercial_masters.infrastructure.groups import (
    group_key,
    group_label,
    groups_of_nits,
    groups_of_salespeople,
)
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    CustomerModel,
    ProductModel,
)
from app.modules.supplier_supports.domain import scope
from app.modules.supplier_supports.domain.entities import (
    Conflict,
    DoubleSupport,
    Issue,
    LoadPlan,
    LoadResult,
    Support,
    SupportCost,
    SupportData,
    SupportRow,
    Tier,
    Trace,
    customer_level,
)
from app.modules.supplier_supports.domain.filters import (
    FIELDS,
    Condition,
    Group,
    SearchSpec,
    SortKey,
)
from app.modules.supplier_supports.domain.overlap import Supersede, overlaps
from app.modules.supplier_supports.domain.validity import expiring_until
from app.modules.supplier_supports.domain.vocabulary import EXPIRING, VALIDITY_FILTERS
from app.modules.supplier_supports.infrastructure.costs import upsert_costs
from app.modules.supplier_supports.infrastructure.models import (
    SupplierSupportAttachmentModel,
    SupplierSupportCostModel,
    SupplierSupportLoadModel,
    SupplierSupportModel,
    SupplierSupportTierModel,
)
from app.modules.supplier_supports.infrastructure.publication import queue_load, queue_supports

S = SupplierSupportModel
# Ids per IN list when a selection has no limit (a deletion, 2026-12-04).
_ID_BATCH = 5000
A = SupplierSupportAttachmentModel
_SCALAR_FIELDS = tuple(
    item.name
    for item in dataclass_fields(SupportData)
    if item.name not in {"issues", "tiers", "regionals", "business_units", "channels"}
)
_ARRAY_FIELDS = ("regionals", "business_units", "channels")

_SUPPORT_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    name: getattr(S, name) for name in FIELDS if "." not in name
}
_JOINED_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    "supplier.code": CommercialSupplierModel.code,
    "supplier.name": CommercialSupplierModel.name,
    "product.description": ProductModel.description,
    "product.brand": ProductModel.brand,
    "product.category": ProductModel.category,
    "product.subcategory": ProductModel.subcategory,
    "product.line": ProductModel.product_line,
    "product.manufacturer": ProductModel.manufacturer,
    "product.is_active": ProductModel.is_active,
}
_CUSTOMER_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    "customer.channel": CustomerModel.channel,
    "customer.business_unit": CustomerModel.business_unit,
    "customer.business_group": CustomerModel.business_group,
    "customer.city": CustomerModel.city,
    "customer.salesperson": CustomerModel.salesperson_name,
    "customer.is_active": CustomerModel.is_active,
}
_SORT_COLUMNS: dict[str, InstrumentedAttribute[Any]] = {
    **{name: column for name, column in _SUPPORT_COLUMNS.items() if FIELDS[name].sortable},
    **{name: column for name, column in _JOINED_COLUMNS.items() if FIELDS[name].sortable},
}


def _data(model: SupplierSupportModel, tiers: Sequence[SupplierSupportTierModel]) -> SupportData:
    values: dict[str, Any] = {name: getattr(model, name) for name in _SCALAR_FIELDS}
    for name in _ARRAY_FIELDS:
        values[name] = tuple(getattr(model, name) or ())
    values["issues"] = tuple(
        Issue(item["code"], item.get("detail"), item.get("field")) for item in model.issues or ()
    )
    values["tiers"] = tuple(
        Tier(tier.threshold_type, tier.from_value, tier.to_value, tier.value)
        for tier in sorted(tiers, key=lambda value: value.position)
    )
    return SupportData(**values)


def _support(model: SupplierSupportModel, tiers: Sequence[SupplierSupportTierModel]) -> Support:
    return Support(
        id=model.id,
        data=_data(model, tiers),
        void_reason=model.void_reason,
        voided_at=model.voided_at,
        created_by=model.created_by,
        updated_by=model.updated_by,
        version=model.version,
        created_at=model.created_at,
        updated_at=model.updated_at,
        last_origin=model.last_origin,
        last_load_id=model.last_load_id,
        internal_request_id=model.internal_request_id,
    )


def _apply(model: SupplierSupportModel, data: SupportData) -> None:
    for name in _SCALAR_FIELDS:
        setattr(model, name, getattr(data, name))
    for name in _ARRAY_FIELDS:
        setattr(model, name, list(getattr(data, name)))
    model.issues = [issue.as_dict() for issue in data.issues]


def _new_model(
    support_id: UUID, data: SupportData, actor: str, now: datetime, trace: Trace
) -> SupplierSupportModel:
    model = SupplierSupportModel(
        id=support_id,
        created_by=actor,
        updated_by=actor,
        version=1,
        created_at=now,
        updated_at=now,
        last_origin=trace.origin,
        last_load_id=trace.load_id,
    )
    _apply(model, data)
    return model


def _stamp(model: SupplierSupportModel, actor: str, now: datetime, trace: Trace) -> None:
    """Next version of a support: who, when and what wrote it."""

    model.version += 1
    model.updated_by = actor
    model.updated_at = now
    model.last_origin = trace.origin
    model.last_load_id = trace.load_id


def _tier_models(support_id: UUID, tiers: Sequence[Tier]) -> list[SupplierSupportTierModel]:
    return [
        SupplierSupportTierModel(
            id=uuid4(),
            support_id=support_id,
            position=index,
            threshold_type=tier.threshold_type,
            from_value=tier.from_value,
            to_value=tier.to_value,
            value=tier.value,
        )
        for index, tier in enumerate(tiers)
    ]


async def _costs(session: Any, ids: Sequence[UUID]) -> dict[UUID, SupportCost]:
    """The DWH cost of these supports, as the daily job left it."""

    if not ids:
        return {}
    rows = await session.execute(
        select(SupplierSupportCostModel).where(SupplierSupportCostModel.support_id.in_(ids))
    )
    return {
        cost.support_id: SupportCost(
            support_id=cost.support_id,
            product_sku=cost.product_sku,
            plan_key=cost.plan_key,
            plan_label=cost.plan_label,
            unit_cost=cost.unit_cost,
            source=cost.source,
            quote_cost=cost.quote_cost,
            inventory_cost=cost.inventory_cost,
            snapshot_date=cost.snapshot_date,
            computed_at=cost.computed_at,
        )
        for cost in rows.scalars()
    }


def _in_force(table: Any, day: date) -> ColumnElement[bool]:
    return and_(
        or_(table.valid_from.is_(None), table.valid_from <= day),
        or_(table.valid_to.is_(None), table.valid_to >= day),
    )


def _expiring(day: date) -> ColumnElement[bool]:
    """In force on ``day`` and ending within a month (:func:`expiring_until`)."""

    return and_(_in_force(S, day), S.valid_to.is_not(None), S.valid_to <= expiring_until(day))


def _same(left: Any, right: Any) -> ColumnElement[bool]:
    return func.coalesce(left, "") == func.coalesce(right, "")


def _conflict_clause(other: Any) -> ColumnElement[bool]:
    """``other`` is a live support over the same scope and period as ``S``."""

    return and_(
        other.id != S.id,
        other.status != "anulado",
        S.status != "anulado",
        # Plain equalities (NULL folded to an empty value) so PostgreSQL can hash-join the
        # self-join; IS NOT DISTINCT FROM would force a nested loop over every pair.
        _same(other.commercial_supplier_id.cast(Text), S.commercial_supplier_id.cast(Text)),
        other.kind == S.kind,
        _same(other.program, S.program),
        _same(other.customer_nit, S.customer_nit),
        _same(other.product_sku, S.product_sku),
        _same(other.supplier_sku, S.supplier_sku),
        _same(other.warehouse, S.warehouse),
        # The same scope as ``overlap.same_scope``: a support per regional or channel of the
        # same reference is not a conflict.
        other.regionals == S.regionals,
        other.channels == S.channels,
        other.business_units == S.business_units,
        # Two supports with no dates at all cannot be told apart in time (successive cost
        # updates of the same line), and a support scoped to nothing is a supplier-wide
        # program: neither is a conflict.
        or_(
            S.valid_from.is_not(None),
            S.valid_to.is_not(None),
            other.valid_from.is_not(None),
            other.valid_to.is_not(None),
        ),
        or_(
            S.customer_nit.is_not(None),
            S.product_sku.is_not(None),
            S.supplier_sku.is_not(None),
            S.warehouse.is_not(None),
        ),
        or_(other.valid_from.is_(None), S.valid_to.is_(None), other.valid_from <= S.valid_to),
        or_(S.valid_from.is_(None), other.valid_to.is_(None), S.valid_from <= other.valid_to),
    )


def _double_clause(other: Any, day: Any) -> ColumnElement[bool]:
    """``other`` is a support of the same supplier and reference for the same customer as ``S``,
    at another level of the hierarchy (branch, NIT, business group), both live on some day from
    ``day`` on (2026-12-22).

    A group's support and a NIT's meet by the group's name, not by the NIT: the group's copies
    leave out the customers that already had their own support.
    """

    live = [
        condition
        for item in (S, other)
        for condition in (
            item.status != "anulado",
            item.is_enabled.is_(True),
            or_(item.valid_to.is_(None), item.valid_to >= day),
        )
    ]
    return and_(
        other.id != S.id,
        other.product_sku == S.product_sku,
        other.commercial_supplier_id == S.commercial_supplier_id,
        *live,
        or_(other.valid_from.is_(None), S.valid_to.is_(None), other.valid_from <= S.valid_to),
        or_(S.valid_from.is_(None), other.valid_to.is_(None), S.valid_from <= other.valid_to),
        or_(
            and_(
                other.group_wide != S.group_wide,
                group_key(other.customer_group) == group_key(S.customer_group),
            ),
            and_(
                other.group_wide.is_(False),
                S.group_wide.is_(False),
                other.customer_nit == S.customer_nit,
                other.customer_branch_id.is_(None) != S.customer_branch_id.is_(None),
            ),
        ),
    )


def _today() -> ColumnElement[date]:
    """Today in Bogotá, for the database."""

    return func.date(func.timezone("America/Bogota", func.now()))


def _lower(column: Any) -> Any:
    return func.lower(func.coalesce(column, ""))


def _leaf(column: Any, kind: str, condition: Condition) -> ColumnElement[bool]:
    op, value = condition.op, condition.value
    if op == "is_null":
        return column.is_(None)
    if op == "not_null":
        return column.is_not(None)
    if kind == "array":
        if op == "overlaps":
            return column.overlap(value)
        if op == "contains_all":
            return column.contains(value)
        size = func.coalesce(func.cardinality(column), 0)
        return size == 0 if op == "is_empty" else size > 0
    if kind == "issues":
        if op == "overlaps":
            return or_(*[column.contains([{"code": code}]) for code in value])
        size = func.jsonb_array_length(column)
        return size == 0 if op == "is_empty" else size > 0
    if kind == "text":
        if op == "eq":
            return _lower(column) == value.lower()
        if op == "neq":
            return _lower(column) != value.lower()
        if op == "in":
            return _lower(column).in_([item.lower() for item in value])
        if op == "nin":
            return not_(_lower(column).in_([item.lower() for item in value]))
        if op == "contains":
            return column.icontains(value, autoescape=True)
        return column.istartswith(value, autoescape=True)
    if kind == "bool":
        return column.is_(value)
    if op == "eq":
        return column == value
    if op == "neq":
        return column.is_distinct_from(value)
    if op == "in":
        return column.in_(value)
    if op == "nin":
        return not_(column.in_(value))
    if op == "gt":
        return column > value
    if op == "gte":
        return column >= value
    if op == "lt":
        return column < value
    if op == "lte":
        return column <= value
    return column.between(value[0], value[1])


def _compile(node: Condition | Group) -> ColumnElement[bool]:
    if isinstance(node, Group):
        parts = [_compile(item) for item in node.items]
        if not parts:
            return true()
        return and_(*parts) if node.match == "all" else or_(*parts)
    kind = FIELDS[node.field].type
    if node.field in _CUSTOMER_COLUMNS:
        inner = _leaf(_CUSTOMER_COLUMNS[node.field], kind, node)
        return select(literal(1)).where(CustomerModel.nit == S.customer_nit, inner).exists()
    if node.field == "issues.code":
        return _leaf(S.issues, kind, node)
    column = (
        _JOINED_COLUMNS[node.field]
        if node.field in _JOINED_COLUMNS
        else _SUPPORT_COLUMNS[node.field]
    )
    return _leaf(column, kind, node)


def _by_group(groups: Select[Any]) -> ColumnElement[bool]:
    """A business group's support (a ``group_wide`` copy, or a group with no NIT) of one of
    these groups (:func:`group_key`)."""

    return and_(
        S.customer_group.is_not(None),
        or_(S.customer_nit.is_(None), S.group_wide.is_(True)),
        group_key(S.customer_group).in_(groups),
    )


def _in_customers(codes: Sequence[str]) -> ColumnElement[bool]:
    """The supports of the customers of these salespeople, those of their customers'
    business groups (2026-11-20) and the general ones (no NIT, no group); nothing without
    codes (2026-11-19: no customers, no supports).

    By branch since 2026-12-04 (Daniel): a support of the NIT as a whole is seen by whoever
    has a branch of the NIT; one of a branch (NIT-sucursal) only by that branch's seller.
    """

    if not codes:
        return false()
    return or_(
        and_(S.customer_nit.is_(None), S.customer_group.is_(None)),
        _of_sellers(codes),
    )


def _of_sellers(codes: Sequence[str]) -> ColumnElement[bool]:
    """The supports of the customers of these salespeople and of those customers' business
    groups, without the general ones (by branch, as :func:`_in_customers` says)."""

    mine = func.trim(CustomerModel.salesperson_code).in_(list(codes))
    owned = select(CustomerModel.nit).where(mine)
    owned_branches = select(CustomerModel.nit, CustomerModel.branch_id).where(
        mine, CustomerModel.branch_id.is_not(None)
    )
    return or_(
        and_(S.customer_nit.in_(owned), S.customer_branch_id.is_(None)),
        and_(
            S.customer_branch_id.is_not(None),
            tuple_(S.customer_nit, S.customer_branch_id).in_(owned_branches),
        ),
        _by_group(groups_of_salespeople(codes)),
    )


def _same_family(peer: Any, support: Any) -> list[ColumnElement[bool]]:
    """``peer`` is another copy of the same business group's support as ``support``: both
    ``group_wide``, voided or not alike, with the same supplier, class, method, value,
    reference, dates and group."""

    return [
        peer.group_wide.is_(True),
        support.group_wide.is_(True),
        (peer.status == "anulado") == (support.status == "anulado"),
        peer.commercial_supplier_id.is_not_distinct_from(support.commercial_supplier_id),
        peer.kind == support.kind,
        peer.calc_method == support.calc_method,
        peer.supplier_value.is_not_distinct_from(support.supplier_value),
        peer.product_sku.is_not_distinct_from(support.product_sku),
        peer.supplier_sku.is_not_distinct_from(support.supplier_sku),
        peer.valid_from.is_not_distinct_from(support.valid_from),
        peer.valid_to.is_not_distinct_from(support.valid_to),
        group_key(peer.customer_group) == group_key(support.customer_group),
    ]


def _family_key(model: Any) -> ColumnElement[str]:
    """The fields of :func:`_same_family` as one short text (an md5), so the copies of a
    group's support are grouped by one narrow key: a sort over ten wide columns went to disk
    with tens of thousands of copies. Each value is written out, an empty one as ``∅``, so two
    families never share a key."""

    parts = [
        func.cast(model.status == "anulado", Text),
        func.cast(model.commercial_supplier_id, Text),
        model.kind,
        model.calc_method,
        func.cast(model.supplier_value, Text),
        model.product_sku,
        model.supplier_sku,
        func.cast(model.valid_from, Text),
        func.cast(model.valid_to, Text),
        group_key(model.customer_group),
    ]
    return func.md5(func.concat_ws("|", *(func.coalesce(part, "∅") for part in parts)))


def _representatives(nits: Sequence[str] = ()) -> Select[Any]:
    """The id of one copy per business group's support (2026-11-24).

    A group's support is stored once per customer of the group (``group_wide``): the copies
    share supplier, class, method, value, reference, dates and group (:func:`_same_family`).
    The copy of a customer in ``nits`` stands for the group when there is one; otherwise the
    copy of the lowest NIT.

    One pass with a window over the group copies only. The first version asked, row by row,
    whether a lower copy existed (a correlated ``NOT EXISTS``): with thousands of copies of
    one supplier it grew with the square of the copies and the master stopped loading.
    """

    G = aliased(SupplierSupportModel)
    order = [G.customer_nit.asc().nulls_last(), G.id]
    if nits:
        order.insert(0, G.customer_nit.in_(list(nits)).desc())
    ranked = (
        select(
            G.id,
            func.row_number().over(partition_by=_family_key(G), order_by=order).label("rank"),
        )
        .where(G.group_wide.is_(True))
        .subquery()
    )
    return select(ranked.c.id).where(ranked.c.rank == 1)


def _one_copy(nits: Sequence[str] = (), enabled: bool = True) -> ColumnElement[bool]:
    """One row per business group's support (2026-11-23): its copies used to come once per
    customer of the group, which looked like duplicates (:func:`_representatives`). Disabled,
    every copy comes."""

    if not enabled:
        return true()
    return or_(S.group_wide.is_(False), S.id.in_(_representatives(nits)))


def _of_customers(nits: Sequence[str]) -> ColumnElement[bool]:
    """The base search by customer, the general one (2026-11-25): the supports of these NITs,
    for the whole NIT or one of its branches, and those of their business groups. The group
    and NIT-sucursal filters stay narrow: only the group, only the branch.

    Each group's support comes once, by the copy of one of these NITs when there is one
    (:func:`_one_copy` with the NITs, in :meth:`SqlAlchemySupportRepository._conditions`).
    """

    return or_(
        and_(S.customer_nit.in_(list(nits)), S.group_wide.is_(False)),
        _by_group(groups_of_nits(nits)),
    )


def _filled(column: Any) -> ColumnElement[bool]:
    return func.coalesce(func.cardinality(column), 0) > 0


def _without_customer() -> ColumnElement[bool]:
    return and_(S.customer_nit.is_(None), S.customer_group.is_(None))


def _has_product() -> ColumnElement[bool]:
    return or_(
        S.product_sku.is_not(None), S.supplier_sku.is_not(None), S.product_category.is_not(None)
    )


def _customer_scope(kind: str) -> ColumnElement[bool]:
    """The supports assigned to this kind of customer (:func:`scope.customer_scope`). Without a
    customer, a support matches each dimension it has; ``global`` is the one with none."""

    if kind == scope.BRANCH:
        return and_(
            S.customer_nit.is_not(None),
            S.customer_branch_id.is_not(None),
            S.group_wide.is_(False),
        )
    if kind == scope.GROUP:
        return or_(
            S.group_wide.is_(True), and_(S.customer_group.is_not(None), S.customer_nit.is_(None))
        )
    if kind == scope.CUSTOMER:
        return and_(
            S.customer_nit.is_not(None), S.customer_branch_id.is_(None), S.group_wide.is_(False)
        )
    if kind == scope.EVERYONE:
        return and_(
            _without_customer(),
            not_(_filled(S.regionals)),
            not_(_filled(S.business_units)),
            not_(_filled(S.channels)),
        )
    column = {
        scope.REGIONAL: S.regionals,
        scope.BUSINESS_UNIT: S.business_units,
        scope.CHANNEL: S.channels,
    }[kind]
    return and_(_without_customer(), _filled(column))


def _product_scope(kind: str) -> ColumnElement[bool]:
    """The supports assigned to a reference, a category or the whole portfolio."""

    reference = or_(S.product_sku.is_not(None), S.supplier_sku.is_not(None))
    if kind == scope.REFERENCE:
        return reference
    if kind == scope.CATEGORY:
        return and_(not_(reference), S.product_category.is_not(None))
    return not_(_has_product())


def _global() -> ColumnElement[bool]:
    """A support with no customer or no reference (:func:`scope.is_global`)."""

    return or_(_without_customer(), not_(_has_product()))


def _of_branches(pairs: Sequence[tuple[str, str]]) -> ColumnElement[bool]:
    """The base search by NIT-sucursal (2026-11-24): the supports of those branches."""

    return and_(
        or_(
            *(and_(S.customer_nit == nit, S.customer_branch_id == branch) for nit, branch in pairs)
        ),
        S.group_wide.is_(False),
    )


def _of_groups(names: Sequence[str], *, one_copy: bool = True) -> ColumnElement[bool]:
    """The base search by business group (2026-11-23): the supports loaded for the whole
    group, each once, by the group's name as people write it."""

    labels = [group_label(name) for name in names]
    return and_(
        S.customer_group.is_not(None),
        or_(S.customer_nit.is_(None), S.group_wide.is_(True)),
        group_key(S.customer_group).in_(labels),
        _one_copy(enabled=one_copy),
    )


def _free_text(term: str) -> ColumnElement[bool]:
    return or_(
        *[
            column.icontains(term, autoescape=True)
            for column in (
                S.program,
                S.customer_name,
                S.customer_nit,
                S.product_sku,
                S.supplier_sku,
                S.brand,
                S.notes,
                S.conditions,
                CommercialSupplierModel.name,
                ProductModel.description,
            )
        ]
    )


def _order(keys: Sequence[SortKey]) -> list[Any]:
    order: list[Any] = []
    for key in keys:
        column = _SORT_COLUMNS[key.field]
        order.append(column.desc().nulls_last() if key.descending else column.asc().nulls_last())
    if not keys:
        order.append(S.valid_from.desc().nulls_last())
    order.append(S.id)
    return order


def _base() -> Select[Any]:
    return (
        select(
            S,
            CommercialSupplierModel.code,
            CommercialSupplierModel.name,
            ProductModel.description,
            ProductModel.brand,
            ProductModel.pack_factor,
            *(getattr(ProductModel, name) for name in MARGIN_FIELDS),
        )
        .select_from(S)
        .outerjoin(CommercialSupplierModel, CommercialSupplierModel.id == S.commercial_supplier_id)
        .outerjoin(ProductModel, ProductModel.id == S.product_id)
    )


async def customer_profiles(session: Any, nits: Sequence[str]) -> dict[str, tuple[str, str | None]]:
    """``{nit: (margin list, business group)}``: the majority of its active branches decides
    the list; the group is the one most of its branches have."""

    unique = sorted({nit for nit in nits if nit})
    if not unique:
        return {}
    rows = (
        await session.execute(
            select(
                CustomerModel.nit,
                CustomerModel.channel,
                CustomerModel.billing_center_code,
                CustomerModel.sales_team_class,
                CustomerModel.business_group,
                CustomerModel.is_active,
            ).where(CustomerModel.nit.in_(unique))
        )
    ).all()
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(row.nit, []).append(row)
    return {
        nit: (branches_margin_field(branches), majority(b.business_group for b in branches))
        for nit, branches in grouped.items()
    }


def _rows(
    results: Sequence[Any],
    tiers: dict[UUID, list[Any]],
    conflicts: dict[UUID, list[UUID]],
    doubles: dict[UUID, list[DoubleSupport]],
    attachments: dict[UUID, int],
    costs: dict[UUID, SupportCost],
    profiles: dict[str, tuple[str, str | None]],
) -> list[SupportRow]:
    rows = []
    for model, code, name, description, brand, pack, *margins in results:
        margin_field, group = profiles.get(model.customer_nit or "", (None, None))
        rows.append(
            SupportRow(
                support=_support(model, tiers.get(model.id, [])),
                supplier_code=code,
                supplier_name=name,
                product_description=description,
                product_brand=brand,
                conflicts=tuple(conflicts.get(model.id, ())),
                doubles=tuple(doubles.get(model.id, ())),
                attachment_count=attachments.get(model.id, 0),
                dwh_cost=costs.get(model.id),
                product_margins=dict(zip(MARGIN_FIELDS, margins, strict=True)),
                product_pack_factor=pack,
                customer_margin_field=margin_field,
                customer_business_group=group,
            )
        )
    return rows


class SqlAlchemySupportRepository:
    """Store supports with one short-lived session per operation."""

    def __init__(self, database: Database) -> None:
        """Create the repository.

        Args:
            database (Database): Shared database resource.
        """

        self.database = database

    async def _tiers(self, session: Any, ids: Sequence[UUID]) -> dict[UUID, list[Any]]:
        grouped: dict[UUID, list[SupplierSupportTierModel]] = {}
        if not ids:
            return grouped
        rows = await session.execute(
            select(SupplierSupportTierModel).where(SupplierSupportTierModel.support_id.in_(ids))
        )
        for tier in rows.scalars():
            grouped.setdefault(tier.support_id, []).append(tier)
        return grouped

    async def live_in_groups(self, kinds: Sequence[str]) -> list[Support]:
        """Live supports of these classes that share supplier, class, customer and SKU with
        another live one (the only ones that can cross or replace each other)."""

        live = and_(S.status != "anulado", S.is_enabled.is_(True), S.kind.in_(list(kinds)))
        counted = (
            select(
                S.id,
                func.count()
                .over(
                    partition_by=(
                        S.commercial_supplier_id,
                        S.kind,
                        func.coalesce(S.customer_nit, ""),
                        func.coalesce(S.product_sku, S.supplier_sku, ""),
                    )
                )
                .label("peers"),
            )
            .where(live)
            .subquery()
        )
        async with self.database.session_factory() as session:
            models = list(
                (
                    await session.execute(
                        select(S).where(S.id.in_(select(counted.c.id).where(counted.c.peers > 1)))
                    )
                ).scalars()
            )
            tiers = await self._tiers(session, [model.id for model in models])
        return [_support(model, tiers.get(model.id, [])) for model in models]

    async def pricing_context(
        self, product_sku: str | None, customer_nit: str | None
    ) -> tuple[dict[str, Any], Any, str | None, str | None]:
        """``(product margins, pack factor, customer margin list, customer group)`` for a
        support not saved yet (the form preview)."""

        margins: dict[str, Any] = {}
        pack = None
        async with self.database.session_factory() as session:
            if product_sku:
                row = (
                    await session.execute(
                        select(
                            ProductModel.pack_factor,
                            *(getattr(ProductModel, name) for name in MARGIN_FIELDS),
                        ).where(ProductModel.sku == product_sku)
                    )
                ).first()
                if row is not None:
                    pack, *values = row
                    margins = dict(zip(MARGIN_FIELDS, values, strict=True))
            profiles = await customer_profiles(session, [customer_nit] if customer_nit else [])
        field, group = profiles.get(customer_nit or "", (None, None))
        return margins, pack, field, group

    async def overlapping(self, data: SupportData, exclude: Sequence[UUID] = ()) -> list[Support]:
        """Live supports that cross ``data`` (same class and scope, validities that overlap)."""

        conditions = [
            S.status != "anulado",
            S.is_enabled.is_(True),
            S.kind == data.kind,
            _same(S.customer_nit, data.customer_nit),
            # The supports an internal request creates (a margin exception, or a supplier
            # margin request's copy of a guarantee) lie on top of the master: never a crossing.
            S.internal_request_id.is_(None),
        ]
        if data.commercial_supplier_id is None:
            conditions.append(S.commercial_supplier_id.is_(None))
        else:
            conditions.append(S.commercial_supplier_id == data.commercial_supplier_id)
        if data.product_sku:
            conditions.append(S.product_sku == data.product_sku)
        if exclude:
            conditions.append(S.id.not_in(list(exclude)))
        async with self.database.session_factory() as session:
            models = list((await session.execute(select(S).where(*conditions))).scalars())
            tiers = await self._tiers(session, [model.id for model in models])
        supports = [_support(model, tiers.get(model.id, [])) for model in models]
        return [support for support in supports if overlaps(data, support.data)]

    async def _supersede(
        self,
        session: Any,
        items: Sequence[Supersede],
        actor: str,
        now: datetime,
        load_id: UUID | None = None,
    ) -> list[SupplierSupportModel]:
        """Expire or void the supports a new one replaces (locked, version-checked)."""

        changed: list[SupplierSupportModel] = []
        for item in items:
            model = (
                await session.execute(select(S).where(S.id == item.support_id).with_for_update())
            ).scalar_one_or_none()
            if model is None:
                raise NotFoundError(f"Apoyo no encontrado: {item.support_id}")
            if item.version is not None and model.version != item.version:
                raise ConflictError(
                    "Un apoyo cambió mientras guardabas; recarga y vuelve a intentarlo"
                )
            if model.status == "anulado":
                raise ConflictError(f"El apoyo {item.support_id} ya está anulado")
            expires = item.valid_to is not None and (
                model.valid_from is None or model.valid_from <= item.valid_to
            )
            if expires:
                model.valid_to = item.valid_to
                line = f"Vencido al {item.valid_to.isoformat()}: {item.reason}"
                model.notes = f"{model.notes}\n{line}" if model.notes else line
                _stamp(model, actor, now, Trace("vencimiento", load_id))
            else:
                model.status = "anulado"
                model.void_reason = item.reason
                model.voided_at = now
                _stamp(model, actor, now, Trace("anulacion", load_id))
            changed.append(model)
        await session.flush()
        return changed

    async def supersede(
        self, items: Sequence[Supersede], actor: str, now: datetime
    ) -> list[Support]:
        """Expire or void several supports in one transaction (all or none)."""

        async with self.database.session_factory() as session:
            changed = await self._supersede(session, items, actor, now)
            await queue_supports(session, changed)
            await session.commit()
            tiers = await self._tiers(session, [model.id for model in changed])
            return [_support(model, tiers.get(model.id, [])) for model in changed]

    async def create(
        self,
        support_id: UUID,
        data: SupportData,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> Support:
        """Insert a support and its tiers, and queue its first version for the DWH.

        ``supersede`` expires or voids, in the same transaction, the supports it replaces.
        """

        model = _new_model(support_id, data, actor, now, trace or Trace("manual"))
        if data.status == "anulado":
            model.voided_at = now
        tiers = _tier_models(support_id, data.tiers)
        async with self.database.session_factory() as session:
            replaced = await self._supersede(session, supersede, actor, now)
            session.add(model)
            try:
                await session.flush()
                session.add_all(tiers)
                await session.flush()
                await queue_supports(session, [*replaced, model])
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("No se pudo guardar el apoyo (referencia duplicada)") from exc
            return _support(model, tiers)

    async def create_many(
        self,
        items: Sequence[tuple[UUID, SupportData]],
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> list[Support]:
        """Insert several supports and their tiers in one transaction: all or none."""

        origin = trace or Trace("lote")
        models = [
            (
                _new_model(support_id, data, actor, now, origin),
                _tier_models(support_id, data.tiers),
            )
            for support_id, data in items
        ]
        async with self.database.session_factory() as session:
            replaced = await self._supersede(session, supersede, actor, now)
            session.add_all([model for model, _ in models])
            try:
                await session.flush()
                session.add_all([tier for _, tiers in models for tier in tiers])
                await session.flush()
                await queue_supports(session, [*replaced, *(model for model, _ in models)])
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("No se pudo guardar el lote (referencia duplicada)") from exc
            return [_support(model, tiers) for model, tiers in models]

    async def get(self, support_id: UUID) -> Support | None:
        """One support with its tiers."""

        async with self.database.session_factory() as session:
            model = await session.get(SupplierSupportModel, support_id)
            if model is None:
                return None
            tiers = (await self._tiers(session, [support_id])).get(support_id, [])
            return _support(model, tiers)

    async def get_row(self, support_id: UUID) -> SupportRow | None:
        """One support with joined names and its conflicts."""

        async with self.database.session_factory() as session:
            result = (await session.execute(_base().where(S.id == support_id))).first()
            if result is None:
                return None
            ids = [support_id]
            return _rows(
                [result],
                await self._tiers(session, ids),
                await self._conflict_ids(session, ids),
                await self._doubles(session, ids),
                await self._attachment_counts(session, ids),
                await _costs(session, ids),
                await customer_profiles(session, [result[0].customer_nit]),
            )[0]

    async def update(
        self,
        support_id: UUID,
        data: SupportData,
        expected_version: int,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
        supersede: Sequence[Supersede] = (),
    ) -> Support:
        """Replace a support's data when its version still matches."""

        async with self.database.session_factory() as session:
            model = (
                await session.execute(
                    select(SupplierSupportModel).where(S.id == support_id).with_for_update()
                )
            ).scalar_one_or_none()
            if model is None:
                raise NotFoundError("Apoyo no encontrado")
            if model.version != expected_version:
                raise ConflictError("El apoyo cambió desde que lo abriste; recárgalo")
            replaced = await self._supersede(session, supersede, actor, now)
            tiers = await self._replace(session, model, data, actor, now, trace or Trace("edicion"))
            try:
                await queue_supports(session, [*replaced, model])
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("No se pudo guardar el apoyo (referencia duplicada)") from exc
            return _support(model, tiers)

    async def _replace(
        self,
        session: Any,
        model: SupplierSupportModel,
        data: SupportData,
        actor: str,
        now: datetime,
        trace: Trace,
    ) -> list[SupplierSupportTierModel]:
        """Write new data on a locked support: next version, new tiers (flushed)."""

        _apply(model, data)
        _stamp(model, actor, now, trace)
        old = await self._tiers(session, [model.id])
        for tier in old.get(model.id, []):
            await session.delete(tier)
        await session.flush()
        tiers = _tier_models(model.id, data.tiers)
        session.add_all(tiers)
        await session.flush()
        return tiers

    async def void(
        self,
        support_id: UUID,
        reason: str,
        expected_version: int,
        actor: str,
        now: datetime,
        trace: Trace | None = None,
    ) -> Support:
        """Mark a support as voided when its version still matches."""

        async with self.database.session_factory() as session:
            model = (
                await session.execute(
                    select(SupplierSupportModel).where(S.id == support_id).with_for_update()
                )
            ).scalar_one_or_none()
            if model is None:
                raise NotFoundError("Apoyo no encontrado")
            if model.version != expected_version:
                raise ConflictError("El apoyo cambió desde que lo abriste; recárgalo")
            model.status = "anulado"
            model.void_reason = reason
            model.voided_at = now
            _stamp(model, actor, now, trace or Trace("anulacion"))
            await session.flush()
            await queue_supports(session, [model])
            await session.commit()
            tiers = (await self._tiers(session, [support_id])).get(support_id, [])
            return _support(model, tiers)

    async def live_for_suppliers(self, supplier_ids: Sequence[UUID]) -> list[Support]:
        """Supports of these suppliers that are not voided, with their tiers."""

        if not supplier_ids:
            return []
        async with self.database.session_factory() as session:
            models = list(
                (
                    await session.execute(
                        select(S).where(
                            S.commercial_supplier_id.in_(list(supplier_ids)),
                            S.status != "anulado",
                        )
                    )
                ).scalars()
            )
            tiers = await self._tiers(session, [model.id for model in models])
            return [_support(model, tiers.get(model.id, [])) for model in models]

    async def apply_load(self, plan: LoadPlan, actor: str, now: datetime) -> LoadResult:
        """Write a bulk load in one transaction; a support changed meanwhile aborts it."""

        trace = Trace("carga", plan.load_id)
        load = SupplierSupportLoadModel(
            id=plan.load_id,
            file_name=plan.file_name[:300],
            file_sha256=plan.file_sha256,
            supplier_code=plan.supplier_code,
            sheet=plan.sheet,
            actor=actor,
            created_at=now,
            rows_read=plan.rows_read,
            created=len(plan.creates),
            updated=len(plan.updates),
            unchanged=plan.unchanged,
            missing=plan.missing,
            # Closed by the load: missing ones expired, plus those crossed or not validated.
            expired=len(plan.expirations) + len(plan.retirements),
        )
        async with self.database.session_factory() as session:
            try:
                session.add(load)
                await session.flush()
                written: list[SupplierSupportModel] = await self._supersede(
                    session, plan.retirements, actor, now, plan.load_id
                )
                for support_id, data in plan.creates:
                    model = _new_model(support_id, data, actor, now, trace)
                    session.add(model)
                    written.append(model)
                await session.flush()
                session.add_all(
                    [
                        tier
                        for support_id, data in plan.creates
                        for tier in _tier_models(support_id, data.tiers)
                    ]
                )
                locked = await self._lock(
                    session,
                    [support_id for support_id, _, _ in plan.updates]
                    + [support_id for support_id, _, _ in plan.expirations],
                )
                for support_id, version, data in plan.updates:
                    model = self._expect(locked, support_id, version)
                    await self._replace(session, model, data, actor, now, trace)
                    written.append(model)
                for support_id, version, last_day in plan.expirations:
                    model = self._expect(locked, support_id, version)
                    model.valid_to = last_day
                    _stamp(model, actor, now, Trace("vencimiento", plan.load_id))
                    written.append(model)
                await session.flush()
                # The cost of the file's supports is part of the load (same transaction).
                await upsert_costs(session, plan.costs, now)
                await queue_supports(session, written, not_before=plan.publish_not_before)
                await queue_load(session, load)
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ConflictError("No se pudo guardar la carga (referencia duplicada)") from exc
        return LoadResult(
            load_id=plan.load_id,
            created=tuple(support_id for support_id, _ in plan.creates),
            updated=tuple(support_id for support_id, _, _ in plan.updates),
            expired=tuple(support_id for support_id, _, _ in plan.expirations),
            retired=tuple(item.support_id for item in plan.retirements),
        )

    @staticmethod
    async def _lock(session: Any, ids: Sequence[UUID]) -> dict[UUID, SupplierSupportModel]:
        if not ids:
            return {}
        rows = await session.execute(
            select(S).where(S.id.in_(list(ids))).order_by(S.id).with_for_update()
        )
        return {model.id: model for model in rows.scalars()}

    @staticmethod
    def _expect(
        locked: dict[UUID, SupplierSupportModel], support_id: UUID, version: int
    ) -> SupplierSupportModel:
        model = locked.get(support_id)
        if model is None or model.version != version or model.status == "anulado":
            raise ConflictError(
                "Un apoyo de la carga cambió mientras se procesaba; vuelve a simular la carga"
            )
        return model

    @staticmethod
    def _conditions(spec: SearchSpec, one_copy: bool = True) -> list[ColumnElement[bool]]:
        """The WHERE conditions of a search, shared by the page and the id listing.

        ``one_copy`` shows each business group's support once (the page and its counts); the
        id listing that acts on a search (void, expire, delete, attach) takes every copy, so
        the whole group changes."""

        conditions: list[ColumnElement[bool]] = [_compile(spec.group)]
        if not spec.include_voided and spec.state != "anulado":
            conditions.append(S.status != "anulado")
        validity = spec.state if spec.state in VALIDITY_FILTERS else spec.validity
        if spec.state == "anulado":
            conditions.append(S.status == "anulado")
        elif spec.state == "inactivo":
            conditions.append(and_(S.status != "anulado", S.is_enabled.is_(False)))
        elif spec.state is not None:
            # vigente / vencido / programado: a switched-off support is "inactivo" instead.
            conditions.append(and_(S.status != "anulado", S.is_enabled.is_(True)))
        if spec.needs_review is not None:
            review = S.status == "pendiente_revision"
            conditions.append(review if spec.needs_review else not_(review))
        if validity == "vigente":
            conditions.append(_in_force(S, spec.active_on))
        elif validity == "vencido":
            conditions.append(and_(S.valid_to.is_not(None), S.valid_to < spec.active_on))
        elif validity == "programado":
            conditions.append(and_(S.valid_from.is_not(None), S.valid_from > spec.active_on))
        elif validity == EXPIRING:
            conditions.append(_expiring(spec.active_on))
        if spec.has_issues is not None:
            size = func.jsonb_array_length(S.issues)
            conditions.append(size > 0 if spec.has_issues else size == 0)
        if spec.has_conflicts is not None:
            other = aliased(SupplierSupportModel)
            clause = select(literal(1)).where(_conflict_clause(other)).exists()
            conditions.append(clause if spec.has_conflicts else not_(clause))
        if spec.has_doubles is not None:
            other = aliased(SupplierSupportModel)
            clause = select(literal(1)).where(_double_clause(other, spec.active_on)).exists()
            conditions.append(clause if spec.has_doubles else not_(clause))
        if spec.effective_only:
            winner = aliased(SupplierSupportModel)
            keys = (
                winner.commercial_supplier_id,
                winner.customer_nit,
                winner.product_sku,
                winner.kind,
                winner.program,
            )
            effective = (
                select(winner.id)
                .where(
                    winner.status != "anulado",
                    winner.is_enabled.is_(True),
                    _in_force(winner, spec.active_on),
                )
                .distinct(*keys)
                .order_by(*keys, winner.valid_from.desc().nulls_last(), winner.created_at.desc())
            )
            conditions.append(S.id.in_(effective))
        if spec.q:
            conditions.append(_free_text(spec.q))
        if spec.has_attachments is not None:
            link = select(literal(1)).where(A.support_id == S.id).exists()
            conditions.append(link if spec.has_attachments else not_(link))
        if spec.salesperson_codes is not None:
            conditions.append(_in_customers(spec.salesperson_codes))
        if spec.seller_codes is not None:
            conditions.append(_of_sellers(spec.seller_codes) if spec.seller_codes else false())
        if spec.customer_nits:
            conditions.append(_of_customers(spec.customer_nits))
        if spec.customer_branches:
            conditions.append(_of_branches(spec.customer_branches))
        if spec.business_groups:
            conditions.append(_of_groups(spec.business_groups, one_copy=one_copy))
        if spec.customer_scopes:
            conditions.append(or_(*(_customer_scope(kind) for kind in spec.customer_scopes)))
        if spec.product_scopes:
            conditions.append(or_(*(_product_scope(kind) for kind in spec.product_scopes)))
        if spec.is_global is not None:
            conditions.append(_global() if spec.is_global else not_(_global()))
        if one_copy and not spec.business_groups:
            # Without a customer filter too, each business group's support shows once; with
            # NITs, by the copy of one of them.
            conditions.append(_one_copy(spec.customer_nits))
        return conditions

    async def state_counts(self, spec: SearchSpec) -> dict[str, int]:
        """How many supports of the search are in each state (the KPIs of the master)."""

        unfiltered = replace(spec, state=None, validity=None, include_voided=False)
        day = spec.active_on
        live = and_(S.status != "anulado", S.is_enabled.is_(True))
        counts = {
            "vigente": and_(live, _in_force(S, day)),
            EXPIRING: and_(live, _expiring(day)),
            "programado": and_(live, S.valid_from.is_not(None), S.valid_from > day),
            "vencido": and_(live, S.valid_to.is_not(None), S.valid_to < day),
            "inactivo": S.is_enabled.is_(False),
        }
        async with self.database.session_factory() as session:
            row = (
                await session.execute(
                    select(
                        *(func.count().filter(clause) for clause in counts.values()),
                        func.count(),
                    )
                    .select_from(S)
                    .outerjoin(
                        CommercialSupplierModel,
                        CommercialSupplierModel.id == S.commercial_supplier_id,
                    )
                    .outerjoin(ProductModel, ProductModel.id == S.product_id)
                    .where(*self._conditions(unfiltered))
                )
            ).one()
        return {**dict(zip(counts, map(int, row[:-1]), strict=True)), "total": int(row[-1])}

    async def in_groups_of(self, group: str, salesperson_codes: Sequence[str]) -> bool:
        """Whether one of these salespeople has a customer of this business group."""

        if not salesperson_codes:
            return False
        async with self.database.session_factory() as session:
            found = await session.execute(
                select(literal(1))
                .where(group_key(literal(group)).in_(groups_of_salespeople(salesperson_codes)))
                .limit(1)
            )
            return found.first() is not None

    async def seller_codes(self) -> set[str]:
        """The codes of the salespeople with active customers in the master."""

        code = func.trim(CustomerModel.salesperson_code)
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(code).where(CustomerModel.is_active.is_(True), code != "").distinct()
            )
            return {value for (value,) in rows.all() if value}

    async def customers_of(self, nits: Sequence[str], salesperson_codes: Sequence[str]) -> set[str]:
        """The NITs (of ``nits``) with a branch of one of these salespeople."""

        if not nits or not salesperson_codes:
            return set()
        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(CustomerModel.nit)
                .where(
                    CustomerModel.nit.in_(list(nits)),
                    func.trim(CustomerModel.salesperson_code).in_(list(salesperson_codes)),
                )
                .distinct()
            )
            return {nit for (nit,) in rows.all()}

    async def branch_of(self, nit: str, branch_id: str, salesperson_codes: Sequence[str]) -> bool:
        """Whether that branch of the NIT belongs to one of these salespeople (2026-12-04)."""

        if not salesperson_codes:
            return False
        async with self.database.session_factory() as session:
            found = await session.execute(
                select(literal(1))
                .where(
                    CustomerModel.nit == nit,
                    CustomerModel.branch_id == branch_id,
                    func.trim(CustomerModel.salesperson_code).in_(list(salesperson_codes)),
                )
                .limit(1)
            )
            return found.first() is not None

    async def search_ids(self, spec: SearchSpec, limit: int | None) -> list[UUID]:
        """Ids of the supports a search matches, up to ``limit`` (``None``: all of them, a
        deletion's, 2026-12-04), in the search's order."""

        async with self.database.session_factory() as session:
            rows = await session.execute(
                select(S.id)
                .select_from(S)
                .outerjoin(
                    CommercialSupplierModel, CommercialSupplierModel.id == S.commercial_supplier_id
                )
                .outerjoin(ProductModel, ProductModel.id == S.product_id)
                .where(*self._conditions(spec, one_copy=False))
                .order_by(*_order(spec.sort))
                .limit(limit)
            )
            return [support_id for (support_id,) in rows.all()]

    async def with_group_copies(self, ids: Sequence[UUID]) -> list[UUID]:
        """``ids`` plus the other copies of the business group's supports among them
        (2026-11-23): a group's support is stored once per customer, and the table shows one
        row for all of them, so acting on that row acts on the whole group."""

        if not ids:
            return []
        P = aliased(SupplierSupportModel)
        unique = list(dict.fromkeys(ids))
        copies: list[UUID] = []
        async with self.database.session_factory() as session:
            # In batches: a deletion has no limit (2026-12-04), PostgreSQL's bind parameters do.
            for start in range(0, len(unique), _ID_BATCH):
                rows = await session.execute(
                    select(P.id)
                    .select_from(S)
                    .join(P, and_(*_same_family(P, S)))
                    .where(S.id.in_(unique[start : start + _ID_BATCH]))
                )
                copies.extend(support_id for (support_id,) in rows.all())
        return list(dict.fromkeys([*unique, *copies]))

    async def search(self, spec: SearchSpec) -> tuple[list[SupportRow], int]:
        """Filter, sort and page supports; also returns the total of matches."""

        conditions = self._conditions(spec)
        async with self.database.session_factory() as session:
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(S)
                    .outerjoin(
                        CommercialSupplierModel,
                        CommercialSupplierModel.id == S.commercial_supplier_id,
                    )
                    .outerjoin(ProductModel, ProductModel.id == S.product_id)
                    .where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    _base()
                    .where(*conditions)
                    .order_by(*_order(spec.sort))
                    .offset((spec.page - 1) * spec.size)
                    .limit(spec.size)
                )
            ).all()
            ids = [row[0].id for row in rows]
            built = _rows(
                rows,
                await self._tiers(session, ids),
                await self._conflict_ids(session, ids),
                await self._doubles(session, ids),
                await self._attachment_counts(session, ids),
                await _costs(session, ids),
                await customer_profiles(session, [row[0].customer_nit for row in rows]),
            )
        return built, int(total)

    async def _attachment_counts(self, session: Any, ids: Sequence[UUID]) -> dict[UUID, int]:
        if not ids:
            return {}
        rows = await session.execute(
            select(A.support_id, func.count()).where(A.support_id.in_(ids)).group_by(A.support_id)
        )
        return {support_id: int(count) for support_id, count in rows.all()}

    async def _conflict_ids(self, session: Any, ids: Sequence[UUID]) -> dict[UUID, list[UUID]]:
        found: dict[UUID, list[UUID]] = {}
        if not ids:
            return found
        other = aliased(SupplierSupportModel)
        rows = await session.execute(
            select(S.id, other.id)
            .select_from(S)
            .join(other, _conflict_clause(other))
            .where(S.id.in_(ids))
        )
        for support_id, other_id in rows.all():
            found.setdefault(support_id, []).append(other_id)
        return found

    async def _doubles(self, session: Any, ids: Sequence[UUID]) -> dict[UUID, list[DoubleSupport]]:
        """The supports of each one's customer at another level (:func:`_double_clause`), a
        business group's once and not once per customer."""

        found: dict[UUID, dict[tuple[Any, ...], DoubleSupport]] = {}
        if not ids:
            return {}
        other = aliased(SupplierSupportModel)
        rows = await session.execute(
            select(S.id, other)
            .select_from(S)
            .join(other, _double_clause(other, _today()))
            .where(S.id.in_(ids))
            .order_by(other.customer_nit, other.valid_from, other.id)
        )
        for support_id, model in rows.all():
            data = _support(model, []).data
            item = DoubleSupport(
                id=model.id,
                level=customer_level(data) or "nit",
                **{
                    name: getattr(data, name)
                    for name in (
                        "customer_nit",
                        "customer_name",
                        "customer_branch_id",
                        "customer_group",
                        "kind",
                        "calc_method",
                        "supplier_value",
                        "value_unit",
                        "valid_from",
                        "valid_to",
                    )
                },
            )
            key: tuple[Any, ...] = (model.id,)
            if model.group_wide:
                # One support for the whole group: its NIT is only the copy's.
                item = replace(item, customer_nit=None, customer_name=None)
                key = (item.kind, item.calc_method, item.supplier_value, item.valid_from)
            found.setdefault(support_id, {}).setdefault(key, item)
        return {support_id: list(items.values()) for support_id, items in found.items()}

    async def get_by_source_key(self, source_key: str) -> Support | None:
        """The support loaded from a workbook row, if any."""

        async with self.database.session_factory() as session:
            model = (
                await session.execute(select(S).where(S.source_key == source_key))
            ).scalar_one_or_none()
            if model is None:
                return None
            tiers = (await self._tiers(session, [model.id])).get(model.id, [])
            return _support(model, tiers)

    async def existing_source_keys(self, keys: Sequence[str]) -> set[str]:
        """Which of the given import keys already exist."""

        if not keys:
            return set()
        async with self.database.session_factory() as session:
            rows = await session.execute(select(S.source_key).where(S.source_key.in_(keys)))
            return {key for (key,) in rows.all()}

    async def conflicts(self, support_id: UUID) -> list[Conflict]:
        """Supports overlapping this one over the same scope."""

        other = aliased(SupplierSupportModel)
        async with self.database.session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(other)
                        .select_from(S)
                        .join(other, _conflict_clause(other))
                        .where(S.id == support_id)
                        .order_by(other.valid_from.desc().nulls_last(), other.id)
                    )
                )
                .scalars()
                .all()
            )
        return [
            Conflict(
                id=row.id,
                valid_from=row.valid_from,
                valid_to=row.valid_to,
                program=row.program,
                supplier_value=row.supplier_value,
                calc_method=row.calc_method,
                status=row.status,
            )
            for row in rows
        ]

    async def scope_values(self) -> dict[str, list[str]]:
        """Distinct regionals, business units, channels and programs already used."""

        async with self.database.session_factory() as session:
            result: dict[str, list[str]] = {}
            for name in _ARRAY_FIELDS:
                column = getattr(S, name)
                rows = await session.execute(
                    select(func.unnest(column).label("value")).distinct().order_by("value")
                )
                result[name] = [value for (value,) in rows.all()]
            programs = await session.execute(
                select(S.program).where(S.program.is_not(None)).distinct().order_by(S.program)
            )
            result["programs"] = [value for (value,) in programs.all()]
        return result


# Other repositories of the module that create supports in their own transaction.
new_support_model = _new_model

__all__ = ["SqlAlchemySupportRepository", "new_support_model"]
