"""Read-only access to the supports master and the commercial masters."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, or_, select

from app.infrastructure.database import Database
from app.modules.commercial_masters.domain.margins import (
    MARGIN_FIELDS,
    branches_margin_field,
    customer_margin_field,
    majority,
)
from app.modules.commercial_masters.infrastructure.groups import (
    group_key,
    group_label,
    groups_of_nits,
)
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    CustomerModel,
    ProductModel,
)
from app.modules.order_validation.domain.entities import Agreement, CustomerScope, ProductInfo
from app.modules.order_validation.domain.rules import whole_groups
from app.modules.supplier_supports.domain.ports import SupplierMinimumSource
from app.modules.supplier_supports.domain.pricing import supplier_minimum
from app.modules.supplier_supports.domain.vocabulary import ACTIVE_KINDS, CATEGORY_METHOD
from app.modules.supplier_supports.infrastructure.models import (
    SupplierSupportCostModel,
    SupplierSupportModel,
)

S = SupplierSupportModel
# `source` of the supports imported from the workbook's `Condiciones Especiales` table.
SPECIAL_CONDITIONS_SOURCE = "Condiciones Especiales%"
_CHUNK = 5000
# More NITs than this are not sent as parameters: customer supports are filtered in Python.
_MAX_NITS = 2000


class SqlAlchemyAgreementSource:
    """Candidate supports, product margins and client scope from PostgreSQL."""

    def __init__(self, database: Database, minimum: SupplierMinimumSource | None = None) -> None:
        """Create the source.

        Args:
            database (Database): Shared database resource.
            minimum (SupplierMinimumSource | None): The general «Mínimo apoyado por
                proveedor» (Ajuste de criterios, 2026-12-10): a % Margen Garantizado without
                its own minimum comes out with it, so the quoter, the order release and the
                list updates take it as the line's minimum margin.
        """

        self.database = database
        self.minimum = minimum

    async def agreements(
        self, supplier_codes: Sequence[str], skus: Sequence[str], nits: Sequence[str]
    ) -> list[Agreement]:
        """Supports that may cover the lines of a file, whatever their dates.

        Voided and switched-off supports are left out. Dates are not filtered here: a
        support out of force still tells the person why the line is pending. Supports with
        no supplier (margin exceptions whose supplier did not match) come in by SKU.
        """

        if not supplier_codes and not skus:
            return []
        # A price list of thousands of customers (list 1: 22 thousand NITs) would pass
        # PostgreSQL's 32,767 parameters per query: its customer supports are filtered here.
        many = len(nits) > _MAX_NITS
        wanted = set(nits)
        # A business group's support covers every customer of the group (2026-11-20).
        group_wide = and_(S.group_wide.is_(True), S.customer_group.is_not(None))
        customer = (
            []
            if many
            else [
                or_(
                    S.customer_nit.is_(None),
                    S.customer_nit.in_(list(nits)),
                    and_(group_wide, group_key(S.customer_group).in_(groups_of_nits(nits))),
                )
            ]
        )
        product = or_(S.product_sku.is_(None), S.product_sku.in_(list(skus)))
        query = (
            select(
                S,
                CommercialSupplierModel.code,
                ProductModel.pack_factor,
                SupplierSupportCostModel.unit_cost,
            )
            .outerjoin(
                CommercialSupplierModel, CommercialSupplierModel.id == S.commercial_supplier_id
            )
            .outerjoin(ProductModel, ProductModel.id == S.product_id)
            .outerjoin(SupplierSupportCostModel, SupplierSupportCostModel.support_id == S.id)
            .where(
                S.status != "anulado",
                S.is_enabled.is_(True),
                # Rules v2: only the three classes apply; rebates and budgets wait apart.
                S.kind.in_(ACTIVE_KINDS),
                # The special conditions of the workbook stay documented, not applied: some
                # cannot be automated (docs/condiciones-especiales.md).
                or_(S.source.is_(None), ~S.source.ilike(SPECIAL_CONDITIONS_SOURCE)),
                *customer,
                or_(
                    and_(CommercialSupplierModel.code.in_(list(supplier_codes)), product),
                    and_(S.commercial_supplier_id.is_(None), S.product_sku.in_(list(skus))),
                    # A margin exception by category has neither (2026-12-16): its customer
                    # filter above is what brings it.
                    and_(S.calc_method == CATEGORY_METHOD, S.customer_nit.is_not(None)),
                ),
            )
        )
        async with self.database.session_factory() as session:
            rows = (await session.execute(query)).all()
            groups = await self._groups(session, nits) if many else set()
        general = await self.minimum.supplier_minimum() if self.minimum and rows else None

        def wanted_row(model: SupplierSupportModel) -> bool:
            if not many or model.customer_nit is None or model.customer_nit in wanted:
                return True
            return bool(model.group_wide) and group_label(model.customer_group) in groups

        found = [
            (
                Agreement(
                    id=model.id,
                    supplier_code=code,
                    kind=model.kind,
                    calc_method=model.calc_method,
                    status=model.status,
                    program=model.program,
                    customer_nit=model.customer_nit,
                    product_sku=model.product_sku,
                    regionals=tuple(model.regionals or ()),
                    business_units=tuple(model.business_units or ()),
                    channels=tuple(model.channels or ()),
                    warehouse=model.warehouse,
                    supplier_value=model.supplier_value,
                    target_margin_pct=model.target_margin_pct,
                    min_margin_pct=model.min_margin_pct,
                    list_margin_pct=model.list_margin_pct,
                    reference_cost=model.reference_cost,
                    reference_list_price=model.reference_list_price,
                    min_quantity=model.min_quantity,
                    valid_from=model.valid_from,
                    valid_to=model.valid_to,
                    value_unit=model.value_unit,
                    pack_factor=pack if pack is not None else model.pack_factor,
                    dwh_unit_cost=unit_cost,
                    supported_margin_pct=model.supported_margin_pct,
                    supplier_min_margin_pct=supplier_minimum(
                        model.calc_method, model.supplier_min_margin_pct, general
                    ),
                    customer_branch_id=model.customer_branch_id,
                    customer_group=model.customer_group,
                    promo_warehouses=model.promo_warehouses,
                    product_category=model.product_category,
                ),
                bool(model.group_wide),
            )
            for model, code, pack, unit_cost in rows
            if wanted_row(model)
        ]
        return whole_groups(found, wanted)

    @staticmethod
    async def _groups(session: Any, nits: Sequence[str]) -> set[str]:
        """The groups (:func:`group_label`) of these customers, read in chunks."""

        unique = list(dict.fromkeys(nits))
        found: set[str] = set()
        for start in range(0, len(unique), _CHUNK):
            rows = await session.execute(groups_of_nits(unique[start : start + _CHUNK]).distinct())
            found.update(group_label(value) for (value,) in rows.all())
        return found

    async def products(self, skus: Sequence[str]) -> dict[str, ProductInfo]:
        """Margin by channel and liquor tax of each product."""

        if not skus:
            return {}
        result: dict[str, ProductInfo] = {}
        async with self.database.session_factory() as session:
            for start in range(0, len(skus), _CHUNK):
                rows = (
                    await session.execute(
                        select(
                            ProductModel.sku,
                            ProductModel.liquor_tax,
                            ProductModel.category,
                            *(getattr(ProductModel, name) for name in MARGIN_FIELDS),
                        ).where(ProductModel.sku.in_(list(skus[start : start + _CHUNK])))
                    )
                ).all()
                for sku, tax, category, *margins in rows:
                    result[sku] = ProductInfo(
                        sku=sku,
                        margins=dict(zip(MARGIN_FIELDS, margins, strict=True)),
                        liquor_tax=tax,
                        category=category,
                    )
        return result

    async def customers(self, nits: Sequence[str]) -> dict[str, CustomerScope]:
        """Channel, business unit and regional of each client, merged across branches."""

        if not nits:
            return {}
        unique = list(dict.fromkeys(nits))
        rows = []
        async with self.database.session_factory() as session:
            # In chunks: a price list can have tens of thousands of customers.
            for start in range(0, len(unique), _CHUNK):
                rows += (
                    await session.execute(
                        select(*_SCOPE_COLUMNS).where(
                            CustomerModel.nit.in_(unique[start : start + _CHUNK])
                        )
                    )
                ).all()
        by_nit: dict[str, list] = {}
        for row in rows:
            by_nit.setdefault(row.nit, []).append(row)
        return {nit: customer_scope(nit, branches) for nit, branches in by_nit.items()}

    async def branch_scope(self, nit: str, branch_id: str) -> CustomerScope | None:
        """One branch of a client as the scope of its supports (a quotation by branch,
        2026-11-24): its channel, unit, regional and margin list, and its NIT-sucursal
        supports. ``None`` when the client has no such branch."""

        async with self.database.session_factory() as session:
            rows = (
                await session.execute(
                    select(*_SCOPE_COLUMNS).where(
                        CustomerModel.nit == nit, CustomerModel.branch_id == branch_id
                    )
                )
            ).all()
        if not rows:
            return None
        return customer_scope(nit, rows, branch_id=branch_id)

    async def branch_margins(self, nit: str) -> dict[str, str]:
        """The margin list of each branch of a client, by branch id: a quotation of the whole
        NIT takes the highest one (2026-12-24)."""

        async with self.database.session_factory() as session:
            rows = (
                await session.execute(select(*_SCOPE_COLUMNS).where(CustomerModel.nit == nit))
            ).all()
        return {
            row.branch_id: customer_margin_field(
                row.channel, row.billing_center_code, row.sales_team_class
            )
            for row in rows
            if row.branch_id
        }


_SCOPE_COLUMNS = (
    CustomerModel.nit,
    CustomerModel.channel,
    CustomerModel.business_unit,
    CustomerModel.billing_center,
    CustomerModel.billing_center_code,
    CustomerModel.sales_team_class,
    CustomerModel.branch_id,
    CustomerModel.business_group,
    CustomerModel.is_active,
)


def customer_scope(nit: str, branches: Sequence, branch_id: str | None = None) -> CustomerScope:
    """Merge the branches of a client: every channel, unit and regional counts for the scope;
    the margin list follows the majority of the active branches (C.O., team, channel).

    ``branch_id`` is the one branch quoted (2026-11-24): only then do its NIT-sucursal
    supports apply. The client as a whole has none, so a branch's support never covers it.
    """

    return CustomerScope(
        nit=nit,
        channels=frozenset(b.channel for b in branches if b.channel),
        business_units=frozenset(b.business_unit for b in branches if b.business_unit),
        regionals=frozenset(b.billing_center for b in branches if b.billing_center),
        margin_field=branches_margin_field(branches),
        branches=frozenset({branch_id}) if branch_id else frozenset(),
        business_group=majority(branch.business_group for branch in branches),
    )


__all__ = ["SqlAlchemyAgreementSource"]
