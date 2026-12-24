"""The reads of Resumen 360 over a fake warehouse connection."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

from app.modules.summary360.domain.entities import SummaryFilters
from app.modules.summary360.infrastructure.dwh_source import WarehouseSummary360Source


class FakeConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    async def fetch(self, query, *args, timeout=None, settings=None):
        self.calls.append((query, args))
        if "inventario_corte" in query:
            return [
                {"cutoff": date(2026, 11, 15), "total": Decimal(5), "sellable": Decimal(4)},
                {"cutoff": date(2026, 11, 30), "total": Decimal(10), "sellable": Decimal(9)},
                {"cutoff": date(2026, 12, 7), "total": Decimal(12), "sellable": Decimal(11)},
            ]
        if "cuentas_por_pagar" in query:
            return [
                {"account": "2205", "balance": Decimal(100)},
                {"account": "2210", "balance": Decimal(5)},
                {"account": "2120", "balance": Decimal(50)},  # leasing: not a supplier
            ]
        return [{"value": Decimal(77)}]


FILTERS = SummaryFilters(
    since=date(2026, 1, 1), until=date(2026, 12, 7), year=2026, co="001", category="ASEO"
)


def test_the_last_cut_of_each_month_with_the_filters() -> None:
    connection = FakeConnection()
    source = WarehouseSummary360Source(connection)

    closes = asyncio.run(source.closes(FILTERS, date(2026, 1, 1), date(2026, 12, 7)))

    assert [(close.month, close.cutoff, close.total) for close in closes] == [
        (date(2026, 11, 1), date(2026, 11, 30), Decimal(10)),
        (date(2026, 12, 1), date(2026, 12, 7), Decimal(12)),
    ]
    query, args = connection.calls[0]
    assert query.startswith("/* plataforma:resumen-360 */")
    assert "c.co_bodega = $3" in query and "p.categoria = $4" in query
    assert "coalesce(b.promocional, 'No') <> 'Si'" in query and "!~* $5" in query
    assert args[:4] == (date(2026, 1, 1), date(2026, 12, 7), "001", "ASEO")
    assert "AVERIA" in args[4]


def test_the_payables_count_the_suppliers_accounts_and_are_kept() -> None:
    connection = FakeConnection()
    source = WarehouseSummary360Source(connection)

    first = asyncio.run(source.payables(date(2026, 11, 30)))
    again = asyncio.run(source.payables(date(2026, 11, 30)))

    assert first.value == Decimal(105) and again == first
    assert len(connection.calls) == 1
    assert connection.calls[0][1] == (date(2026, 11, 30),)


def test_the_purchases_with_tax_leave_the_import_costs_out() -> None:
    connection = FakeConnection()
    source = WarehouseSummary360Source(connection)

    value = asyncio.run(source.purchases_with_tax(date(2026, 1, 1), date(2026, 12, 7)))

    assert value == Decimal(77)
    query = connection.calls[0][0]
    assert "valor_neto_local" in query and "not like 'SERVICIO%'" in query
