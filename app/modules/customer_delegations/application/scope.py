"""The sales scope with the delegations (Delegación de clientes, 2026-12-21).

``DelegatedSalesScope`` wraps ``SalesScopeService.scope_for``. It is wired **only** into the
quoter (with the list updates) and the supports; the commercial budget keeps the plain scope,
so a delegate never sees or fills the budget of the salesperson they cover.

Rules:

- Under a commercial view, or when the plain scope is already ``all``, nothing is added.
- The person's classification must be in force (open, within its dates and its catalog entry
  active); without it neither the level nor the delegations count.
- Delegations in force add their codes to ``codes`` and leave them in ``delegated_codes``
  (only the ones the person did not already have); ``none`` becomes ``mine``. A delegated
  code never gives a coordinator's powers: the quoter reads ``base_codes`` for those.
- A classification ``all`` gives every customer **only in the quoter**: the scope is ``all``
  and its ``list_scope`` keeps the person's own portfolio plus the delegated salespeople for
  the list updates (never the general lists). The supports take that ``list_scope`` too.
- The scope is computed once per request (a short cache per caller).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol

from app.modules.customer_delegations.application.levels import in_force_level
from app.modules.customer_delegations.domain.entities import ALL
from app.modules.customer_delegations.domain.ports import DelegationLookup
from app.modules.identity.domain.principal import Principal
from app.modules.salespeople.domain.entities import MINE, NONE, SalesScope

logger = logging.getLogger(__name__)

# Seconds a computed scope is reused for the same caller: one request asks several times.
_REUSE_SECONDS = 5.0


class _BaseScope(Protocol):
    async def scope_for(self, principal: Principal) -> SalesScope: ...


class _Calendar(Protocol):
    def today(self) -> date: ...


class _Roster(Protocol):
    async def sellers(self) -> list: ...


@dataclass(frozen=True)
class _Resolved:
    quoter: SalesScope
    lists: SalesScope


class DelegatedSalesScope:
    """``scope_for`` with the person's classification and delegated salespeople."""

    def __init__(
        self,
        base: _BaseScope,
        delegations: DelegationLookup,
        calendar: _Calendar,
        roster: _Roster | None = None,
        all_level: bool = True,
    ) -> None:
        """Create the scope.

        Args:
            base (_BaseScope): The plain scope (``SalesScopeService``).
            delegations (DelegationLookup): Classifications and delegations.
            calendar (_Calendar): Bogotá's today.
            roster (_Roster | None): The sales force, for the salespeople's names.
            all_level (bool): Whether a classification ``all`` gives every customer: the
                quoter (``True``); the supports read the list scope (``False``).
        """

        self.base = base
        self.delegations = delegations
        self.calendar = calendar
        self.roster = roster
        self.all_level = all_level
        self._cache: dict[tuple, tuple[float, _Resolved]] = {}
        self._names: dict[str, str] | None = None

    async def scope_for(self, principal: Principal) -> SalesScope:
        """The caller's scope with their delegations.

        Args:
            principal (Principal): The caller.

        Returns:
            SalesScope: The quoter's scope (with its ``list_scope``), or the list scope
            when the classification ``all`` does not count here (the supports).
        """

        resolved = await self._resolve(principal)
        return resolved.quoter if self.all_level else resolved.lists

    async def _resolve(self, principal: Principal) -> _Resolved:
        today = self.calendar.today()
        key = (principal, today)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < _REUSE_SECONDS:
            return cached[1]
        resolved = await self._compute(principal, today)
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < _REUSE_SECONDS}
        self._cache[key] = (now, resolved)
        return resolved

    async def _compute(self, principal: Principal, today: date) -> _Resolved:
        base = await self.base.scope_for(principal)
        if principal.view is not None or base.is_all:
            return _Resolved(base, base)
        level, _ = await in_force_level(self.delegations, principal.user_id, today)
        rows = await self.delegations.delegations([principal.user_id])
        if level is None and not rows:
            return _Resolved(base, base)
        # Without a classification in force no delegation counts; the ended ones still
        # explain a refusal («la delegación terminó»).
        active = [row for row in rows if row.in_force(today)] if level is not None else []
        active_codes = {row.seller_code for row in active}
        own = set(base.codes or ())
        extra = tuple(sorted(active_codes - own))
        delegated = tuple(sorted((row.seller_code, row.valid_until) for row in active))
        ended: dict[str, date] = {}
        for row in rows:
            if row.seller_code in active_codes:
                continue
            if row.ended_at is None and row.valid_from > today:
                continue  # scheduled: never given yet
            # Ended by hand, run out, or in force under a classification that is not.
            last = min(row.last_day, today) if row.in_force(today) else row.last_day
            if row.seller_code not in ended or ended[row.seller_code] < last:
                ended[row.seller_code] = last
        lists = replace(
            base,
            scope=MINE if base.scope == NONE and extra else base.scope,
            codes=tuple(sorted(own | set(extra))) if extra else base.codes,
            delegated_codes=extra,
            delegated=delegated,
            ended_delegations=tuple(sorted(ended.items())),
        )
        if level != ALL:
            return _Resolved(lists, lists)
        quoter = replace(lists, scope=ALL, codes=None, list_scope=lists)
        return _Resolved(quoter, lists)

    async def seller_names(self, codes: Sequence[str]) -> dict[str, str]:
        """The names of these salespeople (a code without one is left out).

        Args:
            codes (Sequence[str]): Salesperson codes.

        Returns:
            dict[str, str]: Code to name.
        """

        if self.roster is None or not codes:
            return {}
        if self._names is None:
            try:
                self._names = {
                    entry.code: entry.name for entry in await self.roster.sellers() if entry.name
                }
            except Exception:  # noqa: BLE001 - the names are a convenience
                logger.warning("customer delegations: salespeople names not read")
                return {}
        return {code: self._names[code] for code in codes if code in self._names}
