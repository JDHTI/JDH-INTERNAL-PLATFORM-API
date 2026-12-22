# Seguimiento de ventas (API) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The API of «Seguimiento de ventas»: the month's sales grouped by up to 3 chosen fields, the progress against the budget, and its freeze with the budget's close.

**Architecture:** An extension of `app/modules/commercial_budget`. The budget's job reads each month from the DWH by customer × SKU × C.O. once, stores it in `sales_month_lines` and derives from it the customer totals the budget already uses, so both always match. A query takes the budget board's own rep rows (scope, hidden reps, frozen teams) and joins them in SQL to the lines, so a rep outside the board can never appear.

**Tech Stack:** FastAPI, SQLAlchemy async, PostgreSQL 16, asyncpg COPY, Alembic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-21-seguimiento-ventas-design.md`

The UI is built by the UI session from the contract of Task 5 (Task 7 sends it), in its own PR merged after the API's.

## Global Constraints

- Sale: `sum(subtotal)` without SKU `NC530535` (null-safe), returns included; margin not recomposed.
- C.O. = `coalesce(bodegas.co, ventas.co)`, normalized with `normalize_co`.
- Hasta 3 niveles, in any order, no repeats. Cuts are `periods.window(period)`.
- Promedio mes = sale of the 3 months before ÷ months the row sold (≠ 0).
- Counts only take combinations with net sale > 0 in the cut.
- Key `seguimiento-ventas`, areas `bi` and `comercial`, read only, `member_read=True`.
- Nobody sees sales, customers or filter values outside their scope.
- A closed month's lines are copied once and never again. Closing requires the lines of its 5 months.
- Target: under 3 s per query over the 5 months.
- Alembic head before this work: `0135_order_lines_expired_activity`. Tests use a scratch `DATABASE_URL`.
- No Claude attribution in commits or PRs. PR title in English, body in Spanish.

## Review Focus

1. A rep with an empty scope (no seller code linked) opens the page: no rows and zero totals, not everything.
2. A path or filter that names another rep's customer: no rows, never that customer's sale.
3. A line whose customer or SKU is not in the masters: shows under «(sin dato)», and level totals still equal the board.
4. A month whose lines are not copied yet: the answer lists the missing months instead of showing zeros as real.
5. A row with last-year sales and none this month (a lost customer): it is listed, with variation −100 %.

---

### Task 1: Lines of the month: read, derive, store

**Files:**
- Create: `alembic/versions/0136_sales_tracking.py`
- Modify: `commercial_budget/domain/entities.py`, `domain/rules.py`, `domain/ports.py`, `infrastructure/dwh_source.py`, `infrastructure/models.py`, `infrastructure/repository.py`, `application/service.py` (`refresh`)
- Test: `tests/modules/commercial_budget/{fakes,test_rules,test_service,test_repository_postgres}.py`, new `test_dwh_source.py`

**Interfaces — Produces:**
- `SaleLine(customer_key, sku, co, net, cost, quantity, lines)` (frozen, slots)
- `rules.customer_months(lines: Iterable[SaleLine]) -> list[CustomerMonth]`
- `SalesWarehouse.month_lines(start, following) -> list[SaleLine]` (replaces `month`)
- `MonthLoad.detail_lines: int | None = None` (`None` = lines not copied)
- `BudgetRepository.replace_month(period, sales, now, collections=(), lines=None)`; `replace_lines(period, lines, now) -> int`
- Tables `sales_month_lines` (PK `period, customer_key, sku, co`; index `period, sku`), `sales_tracking_assignments` (PK `period, customer_key`; `salesperson_code`), column `sales_month_loads.detail_lines`

- [ ] **Step 1: Tests.** `customer_months` adds two SKUs of a customer into one `CustomerMonth` with net, cost and lines summed. `refresh`: an open history month without lines is copied whole; a closed month without lines goes to `report["detalle"]`, its customer totals untouched; a closed month with lines is not read. DWH source: `month_lines` maps null C.O. to `""`, `1` to `001`, null SKU to `""`. PostgreSQL: lines are replaced, not added; a closed month that has lines keeps them when `replace_month` arrives late.
- [ ] **Step 2: Run them; expected FAIL** (`SaleLine` missing).
- [ ] **Step 3: Implement.** One DWH query grouped by the three keys; lines stored with `copy_records_to_table` in the same transaction as the load row. Backfill counts lines-only months within `backfill_months`.
- [ ] **Step 4: Run `pytest tests/modules/commercial_budget`; expected PASS. Commit.**

### Task 2: The close freezes the assignment of the five months

**Files:** Modify `application/service.py` (`close`), `infrastructure/repository.py` (`close`, `_drop_snapshot`), `docs/reglas/presupuesto-comercial.md` (close rule). Test: `test_service.py`, `test_repository_postgres.py`.

**Interfaces — Produces:** `close()` writes one `sales_tracking_assignments` row for every customer with lines in `periods.window(period)`; `reopen` deletes them.

- [ ] **Step 1: Tests.** Closing with a window month without lines raises `InvalidInputError` naming the month and «sincroniza». PostgreSQL: after the close, a customer that only bought last year has its frozen rep; moving it in `customers` does not change the row; reopen leaves none.
- [ ] **Step 2: FAIL. Step 3: Implement** in the close's own transaction. **Step 4: PASS. Commit.**

### Task 3: Fields, measures and the grouped query

**Files:** Create `domain/tracking.py`, `infrastructure/tracking_source.py`, `tests/modules/commercial_budget/test_tracking_postgres.py`, `test_tracking_rules.py`.

**Interfaces — Produces:**
- `FIELDS: dict[str, Field]`, keys: `co`, `cliente`, `sucursal`, `canal`, `unidad_negocio`, `grupo_empresarial`, `ciudad`, `departamento`, `zona_logistica`, `vendedor`, `equipo`, `regional`, `proveedor`, `producto`, `categoria`, `subcategoria`, `linea`, `sublinea`, `grupo`, `marca`; `Field(key, label, group)`; `REP_FIELDS = ("vendedor","equipo","regional")`
- `SORTS`: `net, last_year_net, variation, margin, last_year_margin, average_net, quantity, references, customers, suppliers, label`
- `Measures(net, last_year_net, variation, margin, last_year_margin, average_net, average_months, quantity, last_year_quantity, references, last_year_references, customers, last_year_customers, suppliers, last_year_suppliers)`; `measures(row) -> Measures`
- `TrackedRep(code, name, team, regional)`; `LineQuery(period, assignment, reps, filters: Mapping[str, tuple[str,...]])` with `assignment` in `hoy | congelada | foto`
- `TrackingSource.level(query, field, sort, descending, limit, offset) -> list[LevelRow(value, label, measures)]` (asks for `limit + 1`), `.total(query) -> Measures`, `.values(query, field, search, limit) -> list[FieldValue(value, label, net)]`, `.frozen(period) -> bool`

- [ ] **Step 1: Rule tests.** variation `None` when last year ≤ 0 and `-1` with no sale now; average divides by the months with net ≠ 0; margin `None` at net 0.
- [ ] **Step 2: PostgreSQL tests** on a small world (2 reps, 3 customers, 3 SKUs, 5 months): totals of `vendedor` equal `rep_months`; `cliente → proveedor` counts references; a returned SKU (net ≤ 0) is not counted; every field runs as a level, a filter and an option; blank values come as `""`; the frozen assignment wins over `customers`; the `foto` mode takes the snapshot then today's; reps not passed never appear (Review Focus 1, 2, 3, 5).
- [ ] **Step 3: Implement.** SQL fragments come only from `FIELDS`; every value is a bind parameter. Reps enter as `unnest` arrays joined inside.
- [ ] **Step 4: Measure** with 5 months × 110,000 synthetic lines, 70,000 customers and 28,000 products: each level under 3 s. Adjust the query or indexes if not. **Step 5: PASS. Commit.**

### Task 4: The service

**Files:** Create `application/tracking.py`, `tests/modules/commercial_budget/test_tracking_service.py`. Modify `application/service.py`: `board` = permission check + `scoped_board(principal, period, filters)`; `periods` = check + `month_views()`.

**Interfaces — Consumes:** Tasks 1–3. **Produces:** `TrackingService(budget, source, policy)`:
- `permissions(principal)`, `periods(principal)`
- `summary(principal, period, salespeople, teams, regionals) -> Summary(board, comparisons_today, missing_months)`
- `query(principal, period, levels, path, filters, sort, descending, limit, offset) -> LevelView(field, rows, total, has_more, summary flags)`
- `options(principal, period, field, search, filters, limit)`

- [ ] **Step 1: Tests with fakes.** No read → 403. Levels over 3, repeated or unknown, path longer than levels − 1, unknown sort → `InvalidInputError`. A coordinator's query carries only their reps. Filter or path by `equipo`, `regional`, `vendedor` narrows the reps in Python (blank = without a value). `options` ignores the field's own filter. Closed month → `congelada`; closed without a frozen assignment → `foto` and `comparisons_today`. Missing months come from loads without lines (Review Focus 4). Total only on the first page.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS. Commit.**

### Task 5: HTTP, permission and wiring

**Files:** Create `presentation/tracking_router.py`, `tests/modules/commercial_budget/test_tracking_http.py`. Modify `areas/domain/catalog.py`, `domain/modules.py` (`TRACKING = "seguimiento-ventas"`), `v1_containers.py`, `v1_router.py` (prefix `/sales-tracking`), `app_container.py`, `docs/rate-limiting.md` (generated).

**Contract:**
- `GET /sales-tracking/permissions` → `{can_read, scope}`; open, the rest behind the gate
- `GET /sales-tracking/fields` → `[{key, label, group}]`; `GET /sales-tracking/periods` → the budget's `PeriodResponse[]`
- `GET /sales-tracking/{period}/summary?salesperson=&team=&regional=` → `{period, window, totals, options, sales_loaded_at, missing_months, comparisons_today}`
- `POST /sales-tracking/{period}/query` `{levels[0..3], path[], filters[{field, values}], sort="net", descending=true, limit=100 (≤200), offset=0}` → `{level, items[{value, label, ...measures}], total, has_more, missing_months, comparisons_today}`
- `POST /sales-tracking/{period}/options` `{field, q, filters, limit=50 (≤200)}` → `[{value, label, net}]`

- [ ] **Step 1: Tests with real gates.** A Comercial member with a role and no grant reads; an outsider gets 403; an advisor's body holds only their rep; 422 for 4 levels.
- [ ] **Step 2: FAIL. Step 3: Implement. Step 4: PASS, `python -m app.core.rate_policy --write`. Commit.**

### Task 6: Rules and documentation

**Files:** Create `docs/reglas/seguimiento-ventas.md`, `docs/seguimiento-ventas.md`. Modify `docs/permissions.md`, `docs/presupuesto-comercial.md`, `README.md`, `tests/modules/business_rules/test_content.py` if it lists documents.

- [ ] Write them, run `pytest tests/modules/business_rules`, expected PASS. Commit.

### Task 7: Review, PR and UI brief

- [ ] Migrate a scratch database up and down; single head. Full `pytest` and `ruff`.
- [ ] Fresh review of the branch; fix Critical and Important with a failing test first.
- [ ] Push, open the PR, send the UI session the contract and the screen of the spec.
