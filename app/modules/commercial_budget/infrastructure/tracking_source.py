"""Seguimiento de ventas in PostgreSQL: the copied lines grouped by any field.

A level takes two statements over the same picture of the database: the sums of every value,
sorted and cut to the page, and then the references, customer branches and suppliers of the
values of that page. Each reads the lines again instead of keeping them (``not materialized``),
so PostgreSQL works in parallel: 0.4 s instead of 2.4 s for five months of every rep. The SQL is
built only from the fragments of this file; every value a person sends is a bind parameter. The
reps come in as arrays from the budget's board, so a rep out of the person's scope is never read.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.database import Database
from app.modules.commercial_budget.domain import periods
from app.modules.commercial_budget.domain.entities import NO_REP
from app.modules.commercial_budget.domain.tracking import (
    FROZEN,
    NO_DATA,
    PICTURE,
    SORTS,
    TODAY,
    FieldValue,
    LevelRow,
    LineQuery,
    Measures,
    Sums,
    measures,
)


def _of(column: str) -> str:
    """A master's text, blank when it has none."""

    return f"coalesce(btrim({column}), '')"


# Each field's value over the joins of ``_LINES``, and the name of a value ``g.value`` when it is
# not the value itself.
_FIELDS: dict[str, tuple[str, str | None]] = {
    "co": ("l.co", "select x.name from sales_centers x where x.code = g.value"),
    "cliente": (_of("c.nit"), "select max(n.legal_name) from customers n where n.nit = g.value"),
    "sucursal": (
        "l.customer_key",
        "select concat_ws(' · ', nullif(btrim(coalesce(n.branch_name, n.legal_name)), ''), "
        "concat_ws('-', n.nit, n.branch_id)) from customers n where n.cliente_key = g.value",
    ),
    "canal": (_of("c.channel"), None),
    "unidad_negocio": (_of("c.business_unit"), None),
    "grupo_empresarial": (_of("c.business_group"), None),
    "ciudad": (_of("c.city"), None),
    "departamento": (_of("c.department"), None),
    "zona_logistica": (_of("c.logistics_zone"), None),
    "vendedor": ("r.code", "select max(n.name) from reps n where n.code = g.value"),
    "equipo": (_of("r.team"), None),
    "regional": (_of("r.regional"), None),
    "proveedor": (
        _of("p.commercial_supplier_code"),
        "select n.name from commercial_suppliers n where n.code = g.value",
    ),
    "producto": ("l.sku", "select n.description from products n where n.sku = g.value"),
    "categoria": (_of("p.category"), None),
    "subcategoria": (_of("p.subcategory"), None),
    "linea": (_of("p.product_line"), None),
    "sublinea": (_of("p.product_subline"), None),
    "grupo": (_of("p.product_group"), None),
    "marca": (_of("p.brand"), None),
}

_TODAYS_REP = "nullif(btrim(c.salesperson_code), '')"
# Who had the customer: the extra join and the rep's code.
_ASSIGNMENTS: dict[str, tuple[str, str]] = {
    TODAY: ("", _TODAYS_REP),
    FROZEN: (
        "left join sales_tracking_assignments a "
        "on a.period = :period and a.customer_key = l.customer_key",
        "a.salesperson_code",
    ),
    PICTURE: (
        "left join sales_budget_snapshot_customers a "
        "on a.period = :period and a.customer_key = l.customer_key",
        f"case when a.customer_key is null then {_TODAYS_REP} else a.salesperson_code end",
    ),
}

_LINES = """
with reps as (
    select * from unnest(cast(:rep_codes as text[]), cast(:rep_names as text[]),
                         cast(:rep_teams as text[]), cast(:rep_regionals as text[]))
        as r(code, name, team, regional)
), lines as not materialized (
    select {value} as value, l.period, l.customer_key, l.sku,
           p.commercial_supplier_code as supplier, l.net, l.cost, l.quantity
    from sales_month_lines l
    left join customers c on c.cliente_key = l.customer_key
    {assignment}
    join reps r on r.code = coalesce({rep}, '{no_rep}')
    left join products p on p.sku = l.sku
    where l.period = any(cast(:months as text[])) {filters}
), """

_SUMS = """
sums as (
    select value,
           coalesce(sum(net) filter (where period = :period), 0) as net,
           coalesce(sum(cost) filter (where period = :period), 0) as cost,
           coalesce(sum(quantity) filter (where period = :period), 0) as quantity,
           coalesce(sum(net) filter (where period = :last_year), 0) as last_year_net,
           coalesce(sum(cost) filter (where period = :last_year), 0) as last_year_cost,
           coalesce(sum(quantity) filter (where period = :last_year), 0) as last_year_quantity,
           coalesce(sum(net) filter (where period = :before_1), 0) as before_1,
           coalesce(sum(net) filter (where period = :before_2), 0) as before_2,
           coalesce(sum(net) filter (where period = :before_3), 0) as before_3
    from lines group by value
)"""

# How many distinct ones have a positive net sale this month and last year.
_COUNT = """
{name} as (
    select value, count(*) filter (where net > 0) as current,
           count(*) filter (where last_year > 0) as last_year
    from (
        select value, sum(net) filter (where period = :period) as net,
               sum(net) filter (where period = :last_year) as last_year
        from lines
        where period in (:period, :last_year) and coalesce({column}, '') <> '' {only}
        group by value, {column}
    ) each_one
    group by value
)"""
# The same over everything the question reads.
_WHOLE_COUNT = """
{name} as (
    select count(*) filter (where net > 0) as current,
           count(*) filter (where last_year > 0) as last_year
    from (
        select sum(net) filter (where period = :period) as net,
               sum(net) filter (where period = :last_year) as last_year
        from lines
        where period in (:period, :last_year) and coalesce({column}, '') <> ''
        group by {column}
    ) each_one
)"""
_COUNTED = {"references": "sku", "customers": "customer_key", "suppliers": "supplier"}

_SOLD_MONTHS = "((before_1 <> 0)::int + (before_2 <> 0)::int + (before_3 <> 0)::int)"
_ORDER = {
    "net": "net",
    "last_year_net": "last_year_net",
    "variation": "case when last_year_net > 0 then net / last_year_net end",
    "margin": "(net - cost) / nullif(net, 0)",
    "last_year_margin": "(last_year_net - last_year_cost) / nullif(last_year_net, 0)",
    "average_net": f"coalesce((before_1 + before_2 + before_3) / nullif({_SOLD_MONTHS}, 0), 0)",
    "quantity": "quantity",
    "references": "coalesce(ranked.current, 0)",
    "customers": "coalesce(ranked.current, 0)",
    "suppliers": "coalesce(ranked.current, 0)",
    "label": "lower({label})",
}
assert set(_ORDER) == set(SORTS)

_SUMMED = (
    "net",
    "cost",
    "quantity",
    "last_year_net",
    "last_year_cost",
    "last_year_quantity",
    "before_1",
    "before_2",
    "before_3",
)
# The sums of every value, also the ones out of the page: the total without reading again.
_TOTALS = "".join(f", sum({name}) over () as total_{name}" for name in _SUMMED)

_PAGE = """
select g.*, {label} as label {totals}
from sums g {ranked}
where net <> 0 or last_year_net <> 0 or before_1 <> 0 or before_2 <> 0 or before_3 <> 0
order by {order} {direction} nulls last, value
limit :limit offset :offset
"""

_VALUES = """
g as (
    select value, coalesce(sum(net) filter (where period = :period), 0) as net
    from lines group by value
), named as (select g.value, g.net, {label} as label from g)
select value, label, net from named
where cast(:search as text) is null or label ilike :search or value ilike :search
order by net desc, value
limit :limit
"""


def _name(field: str | None) -> str:
    """The SQL of the name of ``g.value``."""

    label = _FIELDS[field][1] if field else None
    return f"nullif(btrim(({label})), '')" if label else "nullif(g.value, '')"


def _label(field: str, value: str, label: str | None) -> str:
    if label:
        return label
    # A customer branch out of the master has only SIESA's key, which says nothing.
    return value if value and field != "sucursal" else NO_DATA


def _like(search: str | None) -> str | None:
    term = (search or "").strip()
    if not term:
        return None
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _lines(query: LineQuery, field: str | None) -> tuple[str, dict[str, Any]]:
    """The ``lines`` of a question and its parameters; without a field, one row for all."""

    join, rep = _ASSIGNMENTS[query.assignment]
    value = _FIELDS[field][0] if field else "''"
    params: dict[str, Any] = {}
    filters = []
    for index, (name, values) in enumerate(query.filters.items()):
        filters.append(f"and {_FIELDS[name][0]} = any(cast(:filter_{index} as text[]))")
        params[f"filter_{index}"] = list(values)
    before = periods.previous_three(query.period)
    params |= {
        "period": query.period,
        "months": list(periods.window(query.period)),
        "rep_codes": [rep.code for rep in query.reps],
        "rep_names": [rep.name for rep in query.reps],
        "rep_teams": [rep.team for rep in query.reps],
        "rep_regionals": [rep.regional for rep in query.reps],
    }
    sums = {
        "last_year": periods.last_year(query.period),
        **{f"before_{index}": month for index, month in enumerate(before, 1)},
    }
    statement = _LINES.format(
        value=value,
        assignment=join,
        rep=rep,
        no_rep=NO_REP,
        filters="\n      ".join(filters),
    )
    return statement, params | sums


def _measures(
    row: Mapping[str, Any], counts: Mapping[str, tuple[int, int]], prefix: str = ""
) -> Measures:
    none = (0, 0)
    row = {name: row[prefix + name] for name in _SUMMED}
    references, customers, suppliers = (counts.get(name, none) for name in _COUNTED)
    return measures(
        Sums(
            net=row["net"],
            cost=row["cost"],
            quantity=row["quantity"],
            last_year_net=row["last_year_net"],
            last_year_cost=row["last_year_cost"],
            last_year_quantity=row["last_year_quantity"],
            previous=(row["before_1"], row["before_2"], row["before_3"]),
            references=references[0],
            last_year_references=references[1],
            customers=customers[0],
            last_year_customers=customers[1],
            suppliers=suppliers[0],
            last_year_suppliers=suppliers[1],
        )
    )


def _level_rows(field: str, rows: list[tuple[Mapping[str, Any], Measures]]) -> list[LevelRow]:
    return [
        LevelRow(row["value"], _label(field, row["value"], row["label"]), figures)
        for row, figures in rows
    ]


class SqlTrackingSource:
    """The month's sales by any field, from ``sales_month_lines``."""

    def __init__(self, database: Database) -> None:
        self.database = database

    @asynccontextmanager
    async def _reading(self) -> AsyncIterator[AsyncSession]:
        """One picture of the database for every statement of a question: the job may be
        replacing a month."""

        async with self.database.session_factory() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            # The sorts and hashes of the lines in memory, for this question only. It counts per
            # step and per worker: 16 MB took the same time as 64.
            await session.execute(text("set local work_mem = '16MB'"))
            await session.execute(text("set local jit = off"))
            yield session

    async def _rows(
        self,
        query: LineQuery,
        field: str | None,
        sort: str,
        descending: bool,
        limit: int,
        offset: int,
        with_total: bool = False,
    ) -> tuple[list[tuple[Mapping[str, Any], Measures]], Measures]:
        lines, params = _lines(query, field)
        label = _name(field)
        counted = _COUNTED.get(sort)
        ranked = "," + _COUNT.format(name="ranked", column=counted, only="") if counted else ""
        page = _PAGE.format(
            label=label,
            ranked="left join ranked using (value)" if counted else "",
            order=_ORDER[sort].format(label=label),
            direction="desc" if descending else "asc",
            totals=_TOTALS if with_total else "",
        )
        counts = [
            _COUNT.format(
                name=f"counted_{name}", column=column, only="and value = any(cast(:page as text[]))"
            )
            for name, column in _COUNTED.items()
        ]
        union = [
            f"select '{name}' as name, value, current, last_year from counted_{name}"
            for name in _COUNTED
        ]
        if with_total:
            counts += [
                _WHOLE_COUNT.format(name=f"whole_{name}", column=column)
                for name, column in _COUNTED.items()
            ]
            union += [
                f"select '{name}', null, current, last_year from whole_{name}" for name in _COUNTED
            ]
        async with self._reading() as session:
            found = await session.execute(
                text(f"{lines}{_SUMS}{ranked}{page}"), {**params, "limit": limit, "offset": offset}
            )
            rows = list(found.mappings())
            values = [row["value"] for row in rows]
            # ``None`` is the total: no field has it as a value.
            by_value: dict[str | None, dict[str, tuple[int, int]]] = {
                value: {} for value in [None, *values]
            }
            if rows:
                found = await session.execute(
                    text(f"{lines}{','.join(counts)}\n{' union all '.join(union)}"),
                    {**params, "page": values},
                )
                for item in found.mappings():
                    by_value[item["value"]][item["name"]] = (item["current"], item["last_year"])
        total = _measures(rows[0], by_value[None], "total_") if with_total and rows else Measures()
        return [(row, _measures(row, by_value[row["value"]])) for row in rows], total

    async def level(
        self,
        query: LineQuery,
        field: str,
        *,
        sort: str = "net",
        descending: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[LevelRow]:
        """The values of ``field`` with a sale in any of the five months, sorted; the ones
        with no figure to sort by go last."""

        if not query.reps:
            return []
        rows, _ = await self._rows(query, field, sort, descending, limit, offset)
        return _level_rows(field, rows)

    async def first_page(
        self,
        query: LineQuery,
        field: str,
        *,
        sort: str = "net",
        descending: bool = True,
        limit: int = 100,
    ) -> tuple[list[LevelRow], Measures]:
        """The first rows of :meth:`level` with :meth:`total`, in one read of the lines."""

        if not query.reps:
            return [], Measures()
        rows, total = await self._rows(query, field, sort, descending, limit, 0, with_total=True)
        return _level_rows(field, rows), total

    async def total(self, query: LineQuery) -> Measures:
        """The figures of everything the question reads."""

        if not query.reps:
            return Measures()
        rows, _ = await self._rows(query, None, "net", True, 1, 0)
        return rows[0][1] if rows else Measures()

    async def values(
        self, query: LineQuery, field: str, search: str | None, limit: int
    ) -> list[FieldValue]:
        """The values of ``field`` with sales in the cuts, the ones that sold most first."""

        if not query.reps:
            return []
        lines, params = _lines(query, field)
        async with self._reading() as session:
            found = await session.execute(
                text(lines + _VALUES.format(label=_name(field))),
                {**params, "search": _like(search), "limit": limit},
            )
            rows = list(found.mappings())
        return [
            FieldValue(row["value"], _label(field, row["value"], row["label"]), row["net"])
            for row in rows
        ]

    async def is_frozen(self, period: str) -> bool:
        """Whether the month was closed with its assignment (since 2026-12-21)."""

        async with self.database.session_factory() as session:
            found = await session.execute(
                text(
                    "select exists(select 1 from sales_tracking_assignments where period = :period)"
                ),
                {"period": period},
            )
            return bool(found.scalar_one())


__all__ = ["SqlTrackingSource"]
