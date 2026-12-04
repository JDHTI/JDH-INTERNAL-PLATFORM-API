"""The legal supplier master as PQRSF sees it, read through the commercial masters."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol

from app.modules.pqrsf.domain.entities import SupplierOption
from app.modules.pqrsf.domain.sales import nit_core

# A text made of digits and NIT separators is searched as a NIT, not as a name.
_NIT_TEXT = re.compile(r"^[\d\s.\-]+$")
_MIN_NIT_DIGITS = 5


class _LegalSupplier(Protocol):
    nit: str
    legal_name: str | None
    branch_name: str | None
    city: str | None


class _Page(Protocol):
    items: Sequence[_LegalSupplier]


class LegalSuppliers(Protocol):
    """What this adapter needs from the commercial masters service."""

    async def list_legal_suppliers(
        self, query: str | None, nit: str | None, is_active: bool | None, page: int, size: int
    ) -> _Page: ...


class MasterSupplierDirectory:
    """Find legal suppliers by NIT or name; one option per NIT (branches collapse)."""

    def __init__(self, masters: LegalSuppliers) -> None:
        """Create the directory.

        Args:
            masters (LegalSuppliers): The commercial masters service.
        """

        self.masters = masters

    async def search(self, query: str, limit: int) -> list[SupplierOption]:
        """Active suppliers whose NIT is the text or whose legal name contains it.

        Args:
            query (str): NIT (with or without check digit) or part of the legal name.
            limit (int): Most results.

        Returns:
            list[SupplierOption]: One per NIT, by name.
        """

        text = " ".join(query.split())
        nit = nit_core(text) if _NIT_TEXT.fullmatch(text) else ""
        if nit and len(nit) >= _MIN_NIT_DIGITS:
            page = await self.masters.list_legal_suppliers(None, nit, True, 1, 20)
        else:
            page = await self.masters.list_legal_suppliers(text, None, True, 1, 50)
        return _options(page.items)[:limit]

    async def find(self, nit: str) -> SupplierOption | None:
        """The supplier with a NIT (any branch, active or not), or ``None``.

        Args:
            nit (str): NIT digits without check digit.

        Returns:
            SupplierOption | None: The supplier, if the master has it.
        """

        page = await self.masters.list_legal_suppliers(None, nit, None, 1, 20)
        options = _options(page.items)
        return options[0] if options else None


def _options(rows: Sequence[_LegalSupplier]) -> list[SupplierOption]:
    seen: dict[str, SupplierOption] = {}
    for row in rows:
        name = " ".join((row.legal_name or row.branch_name or "").split())
        if row.nit and name and row.nit not in seen:
            seen[row.nit] = SupplierOption(nit=row.nit, name=name, city=row.city)
    return sorted(seen.values(), key=lambda option: option.name)
