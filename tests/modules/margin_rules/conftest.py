"""Fakes of Ajuste de márgenes: the products, the rules in memory and the managers."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal

import pytest

from app.core.errors import ConflictError
from app.modules.margin_rules.application.service import MarginRulesService
from app.modules.margin_rules.domain.entities import ProductKey, ProductMarginRow
from app.modules.margin_rules.infrastructure.suppliers_file import read_suppliers
from tests.modules.supplier_supports.conftest import FakeManagers

MARGIN_MANAGER = "analista.bi@jdh.com.co"
MARGIN_READER = "lector.bi@jdh.com.co"
FIELDS = ("margin_list", "margin_wholesale", "margin_mass_food", "margin_market")


def row(sku, code, category="ASEO", subcategory=None, group=None, active=True, margins=None):
    values = dict.fromkeys(FIELDS)
    values.update({name: Decimal(value) for name, value in (margins or {}).items()})
    return ProductMarginRow(
        key=ProductKey(sku, code, category, subcategory, group),
        is_active=active,
        values=values,
        rules=None,
    )


class FakeMarginRepository:
    def __init__(self) -> None:
        self.products: list[ProductMarginRow] = [
            row("1", "233", group="DISPENSADORES"),
            row("2", "233", category="ASEO", group="PAPEL"),
            row("3", "70", category="ALIMENTOS", subcategory="SAL"),
            row("4", "70", category="ASEO", active=False),
            row("5", "1259", category="ALIMENTOS"),
        ]
        self.names = {"233": "FAMILIA SANCELA", "70": "BRINSA S.A.", "1259": "KIVE ANDINA"}
        self.stored_suppliers: dict = {}
        self.stored_exceptions: dict = {}
        self.history: list = []
        self.writes: list = []
        self.live = True
        self.locks = 0

    @asynccontextmanager
    async def exclusive(self):
        self.locks += 1
        yield

    async def is_live(self):
        return self.live

    async def set_live(self, change):
        self.live = True
        self.history.append(change)

    async def delete_supplier(self, code, change):
        self.stored_suppliers.pop(code, None)
        self.history.append(change)

    async def suppliers(self):
        return sorted(self.stored_suppliers.values(), key=lambda item: item.supplier_code)

    async def save_suppliers(self, rows, changes):
        for item in rows:
            self.stored_suppliers[item.supplier_code] = item
        self.history.extend(changes)

    async def exceptions(self):
        return list(self.stored_exceptions.values())

    async def get_exception(self, exception_id):
        return self.stored_exceptions.get(exception_id)

    async def save_exception(self, exception, change):
        for other in self.stored_exceptions.values():
            same = (
                other.id != exception.id
                and other.is_active
                and exception.is_active
                and (other.supplier_code or "") == (exception.supplier_code or "")
                and other.scope == exception.scope
                and other.value.lower() == exception.value.lower()
                and (other.channel or "") == (exception.channel or "")
            )
            if same:
                raise ConflictError("Ya hay una excepción igual")
        self.stored_exceptions[exception.id] = replace(exception)
        self.history.append(change)
        return exception

    async def save_exceptions(self, rows):
        for exception, change in rows:
            await self.save_exception(exception, change)

    async def product_rows(self):
        return list(self.products)

    async def supplier_names(self):
        return dict(self.names)

    async def write_margins(self, rows, actor, at):
        self.writes.append(list(rows))
        by_sku = dict(rows)
        self.products = [
            replace(
                item, values=dict(by_sku[item.key.sku].values), rules=by_sku[item.key.sku].rules
            )
            if item.key.sku in by_sku
            else item
            for item in self.products
        ]
        return len(rows)

    async def log(self, change):
        self.history.append(change)

    async def changes(self, limit=50):
        return list(reversed(self.history))[:limit]


class ReadersAndManagers(FakeManagers):
    def __init__(self, managers, readers) -> None:
        super().__init__(managers)
        self.readers = set(readers)

    async def can_read(self, principal):
        return principal.email in self.readers or await self.is_manager(principal)


@pytest.fixture
def margin_repository() -> FakeMarginRepository:
    return FakeMarginRepository()


@pytest.fixture
def margin_service(margin_repository) -> MarginRulesService:
    return MarginRulesService(
        margin_repository,
        managers=ReadersAndManagers([MARGIN_MANAGER], [MARGIN_READER]),
        reader=read_suppliers,
    )
