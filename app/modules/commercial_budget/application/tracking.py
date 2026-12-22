"""Seguimiento de ventas: what each rep sold in the month, by the fields the person picks.

- ``read`` on ``seguimiento-ventas`` looks; the budget's own permission is not needed.
- The reps are the rows of the budget's board (:class:`BudgetService`): the person's scope, the
  hidden reps and, in a closed month, the teams it was closed with. The sales are read only for
  those reps, so nothing out of the scope is reachable by a filter or a path.
- A month closes with the budget: from then on it reads the assignment frozen with it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.commercial_budget.application.service import (
    BoardView,
    BudgetService,
    Filters,
    PeriodView,
)
from app.modules.commercial_budget.domain.entities import CLOSED, RepRow
from app.modules.commercial_budget.domain.ports import Policy
from app.modules.commercial_budget.domain.tracking import (
    FIELDS,
    FROZEN,
    MAX_LEVELS,
    MAX_ROWS,
    PICTURE,
    REP_FIELDS,
    SORTS,
    TODAY,
    FieldValue,
    LevelRow,
    LineQuery,
    Measures,
    TrackedRep,
)
from app.modules.identity.domain.principal import Principal


class TrackingSource(Protocol):
    """The copied lines, grouped (:class:`SqlTrackingSource`)."""

    async def level(
        self,
        query: LineQuery,
        field: str,
        *,
        sort: str = "net",
        descending: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[LevelRow]: ...

    async def first_page(
        self,
        query: LineQuery,
        field: str,
        *,
        sort: str = "net",
        descending: bool = True,
        limit: int = 100,
    ) -> tuple[list[LevelRow], Measures]: ...

    async def total(self, query: LineQuery) -> Measures: ...

    async def values(
        self, query: LineQuery, field: str, search: str | None, limit: int
    ) -> list[FieldValue]: ...

    async def is_frozen(self, period: str) -> bool: ...


@dataclass(frozen=True)
class TrackingPermissions:
    can_read: bool
    # ``all``, ``team``, ``mine`` or ``none`` (the sales scope).
    scope: str


@dataclass(frozen=True)
class Summary:
    """The progress of the filtered reps against their budget."""

    board: BoardView
    # Months of the cuts that already began and have no detail yet.
    missing_months: list[str]
    # Closed before this module: its comparisons go by today's assignment.
    comparisons_today: bool


@dataclass(frozen=True)
class LevelView:
    """The rows of one level, and the total of the whole question on its first page."""

    level: str | None
    rows: list[LevelRow] = field(default_factory=list)
    has_more: bool = False
    total: Measures | None = None
    missing_months: list[str] = field(default_factory=list)
    comparisons_today: bool = False


@dataclass(frozen=True)
class _Context:
    board: BoardView
    assignment: str
    missing_months: list[str]

    @property
    def comparisons_today(self) -> bool:
        return self.assignment == PICTURE


def _rep_value(row: RepRow, name: str) -> str:
    found = {"vendedor": row.code, "equipo": row.team, "regional": row.regional}[name]
    return (found or "").strip()


def _check_fields(names: Sequence[str]) -> None:
    unknown = [name for name in names if name not in FIELDS]
    if unknown:
        raise InvalidInputError(f"Campo desconocido: {', '.join(unknown)}")


def _check_limit(limit: int, offset: int = 0) -> None:
    if not 1 <= limit <= MAX_ROWS or offset < 0:
        raise InvalidInputError(f"Se piden de 1 a {MAX_ROWS} filas a la vez")


class TrackingService:
    """The month's sales by any field, in each person's scope."""

    def __init__(self, budget: BudgetService, source: TrackingSource, policy: Policy) -> None:
        """Create the service.

        Args:
            budget (BudgetService): The board: reps, scope, budget and close.
            source (TrackingSource): The copied lines, grouped.
            policy (Policy): ``seguimiento-ventas``.
        """

        self.budget = budget
        self.source = source
        self.policy = policy

    async def permissions(self, principal: Principal) -> TrackingPermissions:
        read = await self.policy.can_read(principal)
        scope = (await self.budget.scopes.scope_for(principal)).scope if read else "none"
        return TrackingPermissions(read, scope)

    async def _require_read(self, principal: Principal) -> None:
        if not await self.policy.can_read(principal):
            raise ForbiddenError("No tienes permiso para consultar Seguimiento de ventas")

    async def periods(self, principal: Principal) -> list[PeriodView]:
        """The budget's months, the newest first."""

        await self._require_read(principal)
        return await self.budget.month_views()

    async def _context(
        self, principal: Principal, period: str, filters: Filters | None = None
    ) -> _Context:
        board = await self.budget.scoped_board(principal, period, filters)
        assignment = TODAY
        if board.period.status == CLOSED:
            frozen = await self.source.is_frozen(board.period.period)
            assignment = FROZEN if frozen else PICTURE
        return _Context(board, assignment, await self.budget.months_without_detail(period))

    async def summary(
        self,
        principal: Principal,
        period: str,
        salespeople: Sequence[str] = (),
        teams: Sequence[str] = (),
        regionals: Sequence[str] = (),
    ) -> Summary:
        """The sale, margin and customers of the filtered reps against their budget. The
        budget is by rep, so no other field narrows it."""

        await self._require_read(principal)
        context = await self._context(
            principal,
            period,
            Filters(regionals=regionals, teams=teams, salespeople=salespeople),
        )
        return Summary(context.board, context.missing_months, context.comparisons_today)

    @staticmethod
    def _lines(context: _Context, filters: Mapping[str, Sequence[str]]) -> LineQuery:
        """The lines a question reads: the rep's fields pick the reps, the rest the sales."""

        reps = [
            row
            for row in context.board.rows
            if all(_rep_value(row, name) in filters[name] for name in REP_FIELDS if name in filters)
        ]
        return LineQuery(
            period=context.board.period.period,
            assignment=context.assignment,
            reps=tuple(TrackedRep(row.code, row.name, row.team, row.regional) for row in reps),
            filters={
                name: tuple(values) for name, values in filters.items() if name not in REP_FIELDS
            },
        )

    async def query(
        self,
        principal: Principal,
        period: str,
        levels: Sequence[str],
        path: Sequence[str] = (),
        filters: Mapping[str, Sequence[str]] | None = None,
        sort: str = "net",
        descending: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> LevelView:
        """The rows of the level under ``path``.

        Args:
            principal (Principal): Who asks; only the reps of their scope are read.
            period (str): The month, ``YYYY-MM``.
            levels (Sequence[str]): Up to :data:`MAX_LEVELS` fields, in order; none asks only
                for the total.
            path (Sequence[str]): The values of the levels above the one to read.
            filters (Mapping[str, Sequence[str]] | None): Values per field; blank is «(sin
                dato)».
            sort (str): One of :data:`SORTS`.
            descending (bool): The largest first.
            limit (int): Rows of the page, up to :data:`MAX_ROWS`.
            offset (int): Rows to skip.

        Returns:
            LevelView: The page; the total comes with the first page of the first level (under a
                path it is the row that was opened).

        Raises:
            ForbiddenError: Without the module's permission.
            InvalidInputError: Too many, repeated or unknown fields, a path longer than the
                levels, an unknown order or a bad page.
        """

        await self._require_read(principal)
        filters = dict(filters or {})
        if len(levels) > MAX_LEVELS:
            raise InvalidInputError(f"Se eligen hasta {MAX_LEVELS} niveles")
        if len(set(levels)) != len(levels):
            raise InvalidInputError("Un campo se repite en los niveles")
        _check_fields([*levels, *filters])
        if path and len(path) >= len(levels):
            raise InvalidInputError("La ruta es más larga que los niveles elegidos")
        if sort not in SORTS:
            raise InvalidInputError("Orden desconocido")
        _check_limit(limit, offset)
        for name, value in zip(levels, path, strict=False):
            # Under a value its own filter does not have there is nothing.
            filters[name] = [value] if name not in filters or value in filters[name] else []

        context = await self._context(principal, period)
        lines = self._lines(context, filters)
        level = levels[len(path)] if levels else None

        found: list[LevelRow] = []
        whole: Measures | None = None
        if level is None:
            whole = await self.source.total(lines)
        elif path or offset:
            found = await self.source.level(
                lines, level, sort=sort, descending=descending, limit=limit + 1, offset=offset
            )
        else:
            found, whole = await self.source.first_page(
                lines, level, sort=sort, descending=descending, limit=limit + 1
            )
        return LevelView(
            level=level,
            rows=found[:limit],
            has_more=len(found) > limit,
            total=whole,
            missing_months=context.missing_months,
            comparisons_today=context.comparisons_today,
        )

    async def options(
        self,
        principal: Principal,
        period: str,
        field: str,
        search: str | None = None,
        filters: Mapping[str, Sequence[str]] | None = None,
        limit: int = 50,
    ) -> list[FieldValue]:
        """The values of a field with sales in the month's cuts, under the other filters."""

        await self._require_read(principal)
        others = {name: values for name, values in (filters or {}).items() if name != field}
        _check_fields([field, *others])
        _check_limit(limit)
        context = await self._context(principal, period)
        return await self.source.values(self._lines(context, others), field, search, limit)


__all__ = ["LevelView", "Summary", "TrackingPermissions", "TrackingService", "TrackingSource"]
