"""The supplier involved in an internal request, read from the legal supplier master."""

from types import SimpleNamespace

import pytest

from app.modules.pqrsf.domain.entities import SupplierOption
from app.modules.pqrsf.infrastructure.supplier_directory import MasterSupplierDirectory


def _row(nit: str, legal_name: str | None, branch: str | None = None, city: str | None = None):
    return SimpleNamespace(nit=nit, legal_name=legal_name, branch_name=branch, city=city)


class FakeMasters:
    def __init__(self, rows) -> None:
        self.rows = rows
        self.calls: list[tuple] = []

    async def list_legal_suppliers(self, query, nit, is_active, page, size):
        self.calls.append((query, nit, is_active))
        return SimpleNamespace(items=self.rows)


@pytest.mark.asyncio
async def test_digits_search_by_nit_without_check_digit_and_branches_collapse() -> None:
    masters = FakeMasters(
        [
            _row("800116299", "UNILEVER ANDINA S.A.", "Sede Cali", "Cali"),
            _row("800116299", "UNILEVER ANDINA S.A.", "Sede Bogotá", "Bogotá"),
        ]
    )

    found = await MasterSupplierDirectory(masters).search("800.116.299-1", 10)

    assert masters.calls == [(None, "800116299", True)]
    assert found == [SupplierOption("800116299", "UNILEVER ANDINA S.A.", "Cali")]


@pytest.mark.asyncio
async def test_text_searches_by_name_and_rows_without_a_name_are_left_out() -> None:
    masters = FakeMasters(
        [_row("9001", None, None), _row("9002", "Zeta SAS"), _row("9003", "Alfa")]
    )

    found = await MasterSupplierDirectory(masters).search("  sas  ", 10)

    assert masters.calls == [("sas", None, True)]
    assert [o.name for o in found] == ["Alfa", "Zeta SAS"]


@pytest.mark.asyncio
async def test_find_reads_any_branch_active_or_not() -> None:
    masters = FakeMasters([_row("800116299", None, "Sucursal")])

    found = await MasterSupplierDirectory(masters).find("800116299")

    assert masters.calls == [(None, "800116299", None)]
    assert found == SupplierOption("800116299", "Sucursal", None)
