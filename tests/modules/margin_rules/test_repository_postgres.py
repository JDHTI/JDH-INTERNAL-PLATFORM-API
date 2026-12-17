"""Opt-in: Ajuste de márgenes on PostgreSQL.

Runs with ``SUPPORT_REQUEST_TEST_DATABASE_URL`` (a scratch database at the head revision).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.errors import ConflictError
from app.infrastructure.database import Database
from app.modules.commercial_masters.infrastructure.models import (
    CommercialSupplierModel,
    ProductModel,
)
from app.modules.margin_rules.application.service import MarginRulesService
from app.modules.margin_rules.domain.entities import ExceptionInput
from app.modules.margin_rules.infrastructure.models import (
    MarginExceptionModel,
    MarginRuleChangeModel,
    SupplierMarginModel,
)
from app.modules.margin_rules.infrastructure.repository import SqlAlchemyMarginRulesRepository
from tests.modules.margin_rules.conftest import MARGIN_MANAGER, ReadersAndManagers
from tests.modules.supplier_supports.conftest import person

pytestmark = pytest.mark.skipif(
    not os.getenv("SUPPORT_REQUEST_TEST_DATABASE_URL"),
    reason="Dedicated PostgreSQL integration URL not set",
)


@pytest.fixture
async def database():
    database = Database(os.environ["SUPPORT_REQUEST_TEST_DATABASE_URL"])
    try:
        yield database
    finally:
        await database.dispose()


async def test_write_margins_and_unconfigured(database) -> None:
    code = f"T{uuid4().hex[:8]}"
    other = f"U{uuid4().hex[:8]}"
    skus = [f"MR{uuid4().hex[:10]}" for _ in range(3)]
    async with database.session_factory() as session, session.begin():
        session.add(CommercialSupplierModel(id=uuid4(), code=code, name="PRUEBA MARGEN"))
        session.add(CommercialSupplierModel(id=uuid4(), code=other, name="SIN MARGEN"))
        for sku, supplier, group in (
            (skus[0], code, "DISPENSADORES"),
            (skus[1], code, "PAPEL"),
            (skus[2], other, "PAPEL"),
        ):
            session.add(
                ProductModel(
                    id=uuid4(),
                    producto_key=sku,
                    sku=sku,
                    is_active=True,
                    commercial_supplier_code=supplier,
                    category="ASEO",
                    product_group=group,
                    margin_list=Decimal("0.30"),
                    synced_at=datetime.now(UTC),
                )
            )
    repository = SqlAlchemyMarginRulesRepository(database)
    service = MarginRulesService(repository, ReadersAndManagers([MARGIN_MANAGER], []))
    manager = person(MARGIN_MANAGER)
    try:
        await service.activate(manager)
        assert await repository.is_live() is True
        await service.set_supplier(
            manager,
            code,
            {"food": "0.18", "mayoristas": "0.13", "masivo_food": "0.15", "market": None},
            None,
        )
        created, _ = await service.create_exception(
            manager, ExceptionInput(code, "grupo", "dispensadores", None, "10", None)
        )
        with pytest.raises(ConflictError):
            await service.create_exception(
                manager, ExceptionInput(code, "grupo", "DISPENSADORES", None, "0.11", None)
            )
        async with database.session_factory() as session:
            products = {
                row.sku: row
                for row in (
                    await session.scalars(select(ProductModel).where(ProductModel.sku.in_(skus)))
                ).all()
            }
        assert products[skus[0]].margin_list == Decimal("0.100000")
        assert products[skus[0]].margin_rules["margin_list"] == f"excepcion:{created.id}"
        assert products[skus[0]].margin_source == "regla"
        assert products[skus[1]].margin_list == Decimal("0.180000")
        # Market without its own value takes the supplier's Food Service.
        assert products[skus[1]].margin_market == Decimal("0.180000")
        # Read back from the database, nothing changes on a second recompute.
        assert (await service.recompute("sync")).changed == 0
        # The supplier without margins loses the margin it had.
        assert products[skus[2]].margin_list is None
        overview = await service.overview(manager)
        unconfigured = {item.supplier_code: item for item in overview.unconfigured}
        assert unconfigured[other].active_products == 1
    finally:
        async with database.session_factory() as session, session.begin():
            await session.execute(delete(ProductModel).where(ProductModel.sku.in_(skus)))
            await session.execute(
                delete(MarginExceptionModel).where(MarginExceptionModel.supplier_code == code)
            )
            await session.execute(
                delete(SupplierMarginModel).where(SupplierMarginModel.supplier_code == code)
            )
            await session.execute(
                delete(CommercialSupplierModel).where(
                    CommercialSupplierModel.code.in_([code, other])
                )
            )
            await session.execute(
                delete(MarginRuleChangeModel).where(MarginRuleChangeModel.actor == MARGIN_MANAGER)
            )
