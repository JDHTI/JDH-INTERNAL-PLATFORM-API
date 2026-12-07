"""Test doubles of Inventarios."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from app.modules.inventory.domain.entities import (
    GroupTotals,
    InventoryFilters,
    ItemPage,
    ItemRow,
    Options,
    ProductGroup,
    Warehouse,
    Window,
)
from app.modules.pqrsf.infrastructure.policies import HolidayCalendar

TODAY = date(2026, 12, 7)
TAKEN = datetime(2026, 12, 7, 14, 39, tzinfo=UTC)
NAMES = {"001": "ANTIOQUIA", "003": "CENTRO"}


class FixedCalendar(HolidayCalendar):
    """Colombia's holidays with today fixed."""

    def __init__(self, today: date = TODAY) -> None:
        super().__init__()
        self._today = today

    def today(self) -> date:
        return self._today


def group(key: str | None, stock: str, cost: str, **extra) -> GroupTotals:
    return GroupTotals(
        key=key,
        name=extra.pop("name", NAMES.get(key or "")),
        co=extra.pop("co", key if key in NAMES else None),
        stock_by_segment={"bp": Decimal(stock), "bsp": Decimal(0)},
        stock=Decimal(stock),
        cost=Decimal(cost),
        **extra,
    )


class FakeStockSource:
    """Fixed answers that remember what they were asked."""

    def __init__(self, rows: list[GroupTotals] | None = None) -> None:
        self.rows = rows or [
            group("003", "8052", "22079", out_of_stock=459),
            group("001", "9871", "32214", out_of_stock=1001, overstock=2),
        ]
        self.asked: list[tuple] = []

    async def groups(self, filters: InventoryFilters, window: Window, by: str):
        self.asked.append(("groups", filters, window, by))
        return list(self.rows)

    async def items(
        self, filters, window, *, by_warehouse, status, search, sort, descending, offset, limit
    ):
        self.asked.append(
            ("items", filters, window, by_warehouse, status, search, sort, descending, offset)
        )
        row = ItemRow(
            co="001",
            warehouse="MDE1" if by_warehouse else None,
            sku="10360",
            description="Aceite Multi Fry x20Lt",
            supplier_code="P1",
            supplier="Proveedor",
            category="ALIMENTOS",
            subcategory=None,
            line="ACEITES",
            manufacturer="FABRICANTE",
            stock=Decimal("238"),
            qty=Decimal("1272"),
            stock_by_segment={"bp": Decimal("238")},
            cost=Decimal("1141"),
            qty_sold=Decimal("5000"),
            days=Decimal("18.8"),
            status="normal",
            last_sale=date(2026, 12, 5),
        )
        return ItemPage([row], 1)

    async def options(self) -> Options:
        return Options(
            centers=[("001", "ANTIOQUIA")],
            groups=[ProductGroup("ALIMENTOS", None, "ACEITES")],
            manufacturers=["FABRICANTE"],
            channels=["RESTAURANTES"],
            warehouses=[Warehouse("MDE1", "PRINCIPAL MEDELLIN", "001", "bp", True)],
        )

    async def stock_taken_at(self) -> datetime | None:
        return TAKEN
