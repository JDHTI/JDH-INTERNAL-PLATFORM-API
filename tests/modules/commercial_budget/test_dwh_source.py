"""The month's lines read from the warehouse (Seguimiento de ventas, 2026-12-21)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.modules.commercial_budget.domain import rules
from app.modules.commercial_budget.domain.entities import (
    CustomerCollection,
    CustomerMonth,
    SaleLine,
)
from app.modules.commercial_budget.infrastructure.dwh_source import WarehouseBudgetSource

D = Decimal


class Connection:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.query = ""
        self.args: tuple = ()

    async def fetch(self, query, *args, timeout=None, settings=None):
        self.query, self.args = query, args
        return self.rows


def _row(**values) -> dict:
    return {
        "cliente_key": "c1", "sku": "27914", "co": "1", "net": D(10), "cost": D(8),
        "quantity": D(2), "lines": 1, **values,
    }  # fmt: skip


async def test_the_lines_come_by_customer_reference_and_operation_center() -> None:
    connection = Connection([_row(), _row(sku="", co=None, quantity=None)])
    source = WarehouseBudgetSource(connection)  # type: ignore[arg-type]

    lines = await source.month_lines(date(2026, 11, 1), date(2026, 12, 1))

    assert lines == [
        SaleLine("c1", "27914", "001", D(10), D(8), D(2), 1),
        SaleLine("c1", "", "", D(10), D(8), D(0), 1),
    ]
    assert connection.args == (date(2026, 11, 1), date(2026, 12, 1))
    # The dispatching warehouse's C.O. first, as Ventas y márgenes; no commercial discounts.
    assert "coalesce(b.co, v.co)" in connection.query
    assert "is distinct from 'NC530535'" in connection.query


async def test_two_codes_of_the_same_operation_center_are_one_line() -> None:
    connection = Connection([_row(co="1"), _row(co="001", net=D(5), cost=D(4), quantity=D(1))])
    source = WarehouseBudgetSource(connection)  # type: ignore[arg-type]

    lines = await source.month_lines(date(2026, 11, 1), date(2026, 12, 1))

    assert lines == [SaleLine("c1", "27914", "001", D(15), D(12), D(3), 2)]


async def test_the_collection_counts_two_accounts_and_three_documents_by_document_date() -> None:
    connection = Connection([{"cliente_key": "c1", "amount": D(90), "receipts": 2}])
    source = WarehouseBudgetSource(connection)  # type: ignore[arg-type]

    found = await source.collection(date(2026, 11, 1), date(2026, 12, 1))

    assert found == [CustomerCollection("c1", D(90), 2)]
    assert connection.args == (
        date(2026, 11, 1),
        date(2026, 12, 1),
        ["130505", "280505"],
        ["RC", "RCI", "NCC"],
    )
    assert "consumo.recaudos_cuentas" in connection.query
    assert "r.fecha_docto >= $1 and r.fecha_docto < $2" in connection.query
    # A debit on the account (a reversed receipt) subtracts.
    assert "sum(r.valor_credito - r.valor_debito)" in connection.query


def test_the_customers_months_are_the_sum_of_their_lines() -> None:
    found = rules.customer_months(
        [
            SaleLine("c1", "a", "001", D(10), D(8), D(1), 2),
            SaleLine("c2", "a", "001", D(5), D(4), D(1), 1),
            SaleLine("c1", "b", "003", D(-3), D(-2), D(1), 1),
        ]
    )

    assert found == [CustomerMonth("c1", D(7), D(6), 3), CustomerMonth("c2", D(5), D(4), 1)]
