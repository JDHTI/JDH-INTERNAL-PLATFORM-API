# Ajuste de márgenes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each product's channel margins come from its supplier's margin plus exceptions, recomputed automatically, managed in a new module «Ajuste de márgenes».

**Architecture:** New module `app/modules/margin_rules` (domain engine + tables + service + router). The engine writes the result into the existing `products.margin_*` columns, so every consumer stays unchanged. Recompute runs after a products sync (apply) and after any change in the module.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, openpyxl, pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-ajuste-margenes-design.md`

## Global Constraints

- Channels: `food` → `margin_list`, `mayoristas` → `margin_wholesale`, `masivo_food` → `margin_mass_food`; Market (`margin_market`) only from the supplier, never from exceptions; Market without supplier value → `None` stored (the existing `margin_for` fallback to Food service keeps working).
- Priority per channel: SKU > supplier (grupo > subcategoria > categoria) > general (grupo > subcategoria > categoria) > supplier margin; inside each step a specific channel beats `None` (Todos).
- A product whose supplier has no `supplier_margins` row gets all four margins `None`, even if an exception matches.
- Matching of category/subcategory/group/supplier code: `margins.normalize()` on both sides (accents, case, spaces).
- Margins stored as fractions `Numeric(8, 6)`, 0 < m < 1, quantized `0.000001` half up.
- Module key `ajuste-margenes`, default area `bi`; read gate `require_permission("ajuste-margenes")`; writes `PermissionPolicy(area_slug=None, module="ajuste-margenes")`.
- Migration `0133_margin_rules`, down_revision `0132_budget_collection`; single alembic head.
- Branch `feat/supplier-margins`; tests with `DATABASE_URL=postgresql+asyncpg://x:x@127.0.0.1:1/x`; migration check on `req_att_it`.
- User-facing text in Spanish.

## Review Focus

- Supplier code with extra spaces or the Excel form `"1 - 3M COLOMBIA S.A."` must match product `commercial_supplier_code` `"1"` → Task 1 test `test_supplier_code_from_label`.
- Category spelled with accents/case different from the DWH (`Aseo` vs `ASEO`) still matches → Task 1 test `test_matching_ignores_case_and_accents`.
- Inactive products are recomputed too (they come back active) → Task 3 test `test_recompute_includes_inactive`.
- An empty or failed products sync must not wipe margins: recompute only runs after `apply` with rows read → Task 4 test `test_no_recompute_on_dry_run_or_empty_read`.
- A manual margin edit/upload of channel margins after the switch is rejected, not silently stored → Task 5 test `test_channel_margins_not_editable`.

---

### Task 1: Domain engine

**Files:**
- Create: `app/modules/margin_rules/__init__.py`, `domain/__init__.py`, `domain/entities.py`, `domain/engine.py`
- Test: `tests/modules/margin_rules/__init__.py`, `tests/modules/margin_rules/test_engine.py`

**Interfaces:**
- Produces (`domain/entities.py`):
  - `CHANNELS = ("food", "mayoristas", "masivo_food")`, `CHANNEL_FIELDS = {"food": "margin_list", "mayoristas": "margin_wholesale", "masivo_food": "margin_mass_food"}`, `CHANNEL_LABELS` (Food Service, Mayoristas, Masivo Food), `SCOPES = ("sku", "grupo", "subcategoria", "categoria")`.
  - `@dataclass(frozen=True) SupplierMargin(supplier_code: str, supplier_name: str | None, food: Decimal | None, mayoristas: Decimal | None, masivo_food: Decimal | None, market: Decimal | None, note: str | None = None, updated_by: str | None = None, updated_at: datetime | None = None)`
  - `@dataclass(frozen=True) MarginException(id: UUID, supplier_code: str | None, scope: str, value: str, channel: str | None, margin: Decimal, note: str | None, is_active: bool, created_by: str, created_at: datetime, updated_by: str, updated_at: datetime)`
  - `@dataclass(frozen=True) ProductKey(sku: str, supplier_code: str | None, category: str | None, subcategory: str | None, group: str | None)`
  - `@dataclass(frozen=True) ResolvedMargins(values: dict[str, Decimal | None], rules: dict[str, str | None])` keyed by product field (`margin_list`, `margin_wholesale`, `margin_mass_food`, `margin_market`); `rules` values: `"proveedor"`, `"excepcion:<uuid>"` or `None`.
  - `supplier_code_from_label(text: str | None) -> str | None` (`"1 - 3M COLOMBIA S.A."` → `"1"`, `" 51 "` → `"51"`).
- Produces (`domain/engine.py`): `resolve(product: ProductKey, supplier: SupplierMargin | None, exceptions: Sequence[MarginException]) -> ResolvedMargins` and `class ExceptionIndex` built once from all active exceptions with `matches(product) -> list[MarginException]` (so recompute of ~28k products is not O(n·m)); `resolve` accepts the pre-filtered list.

- [ ] **Step 1: Write failing tests** in `test_engine.py`:
  - `test_supplier_margin_only`: supplier food .18/mayoristas .13/masivo .15/market .18 → values `{margin_list: .18, margin_wholesale: .13, margin_mass_food: .15, margin_market: .18}`, rules all `"proveedor"`.
  - `test_no_supplier_row_means_no_margin`: supplier `None` + matching general exception → all four `None`, rules `None`.
  - `test_market_never_takes_exceptions`: exception categoria ASEO Todos .20 → `margin_market` stays supplier's .18.
  - `test_juniper_channel_beats_all`: supplier 930 food .20/may .18/mas .20; exceptions (930, grupo SIROPE, None, .28) and (930, grupo SIROPE, mayoristas, .22) → food .28, mayoristas .22, masivo .28.
  - `test_priority_sku_over_supplier_over_general`: general grupo DISPENSADORES .12, supplier-233 grupo DISPENSADORES .10, supplier-233 sku X .09 → product X gets .09 everywhere; product Y in the group gets .10.
  - `test_group_beats_subcategory_beats_category` (same level, supplier): categoria .20, subcategoria .19, grupo .21 → .21; without grupo → .19.
  - `test_matching_ignores_case_and_accents`: exception categoria `"Aseo"` matches product category `"ASEO"`; `"PARQUE DE MÁQUINAS"` matches `"PARQUE DE MAQUINAS"`.
  - `test_exception_of_another_supplier_does_not_apply`.
  - `test_supplier_code_from_label`: `"1 - 3M COLOMBIA S.A."` → `"1"`, `"443"` → `"443"`, `""`/`None` → `None`.
  - `test_inactive_exception_ignored` (ExceptionIndex skips `is_active=False`).
- [ ] **Step 2: Run** `.\.venv\Scripts\python.exe -m pytest -q tests/modules/margin_rules/test_engine.py -p no:cacheprovider` → FAIL (module missing).
- [ ] **Step 3: Implement** entities and engine. Order of candidates per channel: `(level, scope_rank, channel_specific)` with level sku=0, supplier=1, general=2; scope_rank grupo=0, subcategoria=1, categoria=2 (sku=0); specific channel before `None`. Use `app.modules.commercial_masters.domain.margins.normalize`.
- [ ] **Step 4: Run** the tests → PASS.
- [ ] **Step 5: Commit** `feat(margin-rules): margin engine by supplier with exceptions`.

### Task 2: Tables and migration

**Files:**
- Create: `app/modules/margin_rules/infrastructure/__init__.py`, `infrastructure/models.py`, `alembic/versions/0133_margin_rules.py`
- Modify: `app/infrastructure/models_registry.py` (register models), `app/modules/commercial_masters/infrastructure/models.py` (add `margin_rules`)

**Interfaces:**
- `supplier_margins`: `supplier_code String(20) PK`, `supplier_name String(200)`, `margin_food/margin_wholesale/margin_mass_food/margin_market Numeric(8,6) null`, `note Text`, `updated_by String(320) not null`, `updated_at timestamptz not null`.
- `margin_exceptions`: `id UUID PK`, `supplier_code String(20) null`, `scope String(20) not null` (CHECK in SCOPES), `value Text not null`, `value_key Text not null` (normalized), `channel String(20) null` (CHECK in CHANNELS), `margin Numeric(8,6) not null` (CHECK >0 and <1), `note Text`, `is_active Boolean default true`, `created_by/created_at/updated_by/updated_at`; CHECK `scope <> 'sku' OR supplier_code IS NOT NULL`; unique index on `(coalesce(supplier_code,''), scope, value_key, coalesce(channel,''))` where `is_active`.
- `margin_rule_changes`: `id UUID PK`, `entity String(20)` (`proveedor`|`excepcion`|`recalculo`), `ref String(60)`, `before JSONB`, `after JSONB`, `actor String(320)`, `at timestamptz` (index on `at`).
- `products.margin_rules JSONB null`.

- [ ] **Step 1:** Write models and migration (upgrade/downgrade).
- [ ] **Step 2: Verify** on scratch DB: `alembic heads` single `0133_margin_rules`; `upgrade head`, `downgrade -1`, `upgrade head` with `DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/req_att_it`.
- [ ] **Step 3: Commit** `feat(margin-rules): tables for supplier margins and exceptions (0133)`.

### Task 3: Repository, recompute and service

**Files:**
- Create: `domain/ports.py`, `infrastructure/repository.py`, `application/__init__.py`, `application/service.py`
- Test: `tests/modules/margin_rules/test_service.py` (fake repository), `tests/modules/margin_rules/test_repository_postgres.py` (skips without Postgres, like other `*_postgres.py`)

**Interfaces:**
- `MarginRulesRepository` (Protocol): `suppliers() -> list[SupplierMargin]`; `upsert_suppliers(rows: Sequence[SupplierMargin], actor, now) -> int`; `exceptions(active_only: bool = False) -> list[MarginException]`; `save_exception(exc: MarginException) -> MarginException`; `get_exception(id) -> MarginException | None`; `product_keys() -> list[tuple[ProductKey, dict[str, Decimal | None], dict[str, str | None] | None]]` (every product, active or not, with current margins and rules); `write_margins(rows: Sequence[tuple[str, ResolvedMargins]], actor, now) -> int` (stamps `margin_source="regla"`); `unconfigured() -> list[UnconfiguredSupplier]` (active products grouped by supplier code/name without a `supplier_margins` row: code, name, product count); `log(entity, ref, before, after, actor, now)`; `changes(limit) -> list[...]`.
- `MarginRulesService(repository, managers: PermissionPolicy)`:
  - `permissions(principal) -> (can_read, can_manage)`
  - `overview(principal)` → suppliers, exceptions, unconfigured, last changes.
  - `set_supplier(principal, code, values, note) -> RecomputeReport`
  - `create_exception(principal, data) / update_exception(principal, id, data) / delete_exception(principal, id)` (delete = `is_active=False`) → each returns the exception and `RecomputeReport`.
  - `import_suppliers(principal, filename, content, apply: bool) -> SupplierImportReport` (Task 6 reader).
  - `recompute(actor: str) -> RecomputeReport(products: int, changed: int, without_supplier: int)`.
  - Validation: margin 0<m<1 (accept 18 or 0.18 via `margins.parse_margin`); `scope` in SCOPES; `channel` in CHANNELS or None; `sku` requires supplier and an existing product of that supplier (`InvalidInputError("La referencia X no es del proveedor Y")`); category/subcategory/group value must exist in products (`InvalidInputError("No hay productos con la categoría «X»")`); supplier code must exist in `commercial_suppliers` or products.

- [ ] **Step 1: Failing tests** (`test_service.py`): `test_recompute_writes_only_changed`, `test_recompute_includes_inactive`, `test_exception_needs_manage` (ForbiddenError for read-only), `test_sku_exception_requires_supplier_and_own_product`, `test_unknown_category_rejected`, `test_create_exception_recomputes_and_logs`, `test_delete_exception_deactivates_and_restores_supplier_margin`, `test_duplicate_active_exception_rejected` (`ConflictError`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** repository (core `update ... where sku = :b_sku` batches like `bulk_update_products`) and service.
- [ ] **Step 4: Run** unit tests → PASS; Postgres test `test_write_margins_and_unconfigured` against `req_att_it` → PASS.
- [ ] **Step 5: Commit** `feat(margin-rules): service, recompute and repository`.

### Task 4: Recompute after products sync

**Files:**
- Modify: `app/modules/commercial_masters/application/sync.py`, `app/v1_0/v1_containers.py`
- Test: `tests/modules/commercial_masters/test_sync.py` (add)

**Interfaces:** `MasterSyncService(..., margins: MarginRecalculator | None = None)` where `MarginRecalculator` Protocol has `recompute(actor: str) -> RecomputeReport`. After `products` synced with `apply` and `read > 0`, call `recompute("sync")` and put `extra["margenes_actualizados"] = report.changed`.

- [ ] **Step 1: Failing tests** `test_recompute_after_products_sync`, `test_no_recompute_on_dry_run_or_empty_read`.
- [ ] **Step 2–4:** implement, wire in container (`margin_rules_service` provider), run → PASS.
- [ ] **Step 5: Commit** `feat(margin-rules): recompute margins after every products sync`.

### Task 5: Router, permissions and products master read-only

**Files:**
- Create: `app/modules/margin_rules/presentation/__init__.py`, `presentation/router.py`
- Modify: `app/modules/areas/domain/catalog.py` (Module `ajuste-margenes`, «Ajuste de márgenes», `("bi",)`), `app/v1_0/v1_router.py` (`/margin-rules`), `app/app_container.py` (wiring), `app/core/rate_policy` output (`python -m app.core.rate_policy --write`), `app/modules/commercial_masters/application/service.py` (`set_product_margins`: channel margins optional; any given → `InvalidInputError("Los márgenes por canal se calculan en Ajuste de márgenes")`; `apply_margin_rows`: channel margin columns ignored, reported as one issue per file), `infrastructure/margins_file.py` (template without channel columns), product response adds `margin_rules`.
- Test: `tests/modules/margin_rules/test_http.py`, updates in `tests/modules/commercial_masters/*` that set channel margins.

**Endpoints** (`/margin-rules`): `GET /permissions`; `GET /overview`; `PUT /suppliers/{code}` body `{food, mayoristas, masivo_food, market, note}`; `GET /exceptions?supplier=&scope=&channel=&q=`; `POST /exceptions`; `PATCH /exceptions/{id}`; `DELETE /exceptions/{id}`; `GET /unconfigured`; `GET /suppliers/template` (xlsx); `POST /suppliers/import?apply=` (multipart); `POST /recompute`; `GET /options?scope=categoria|subcategoria|grupo&q=` (distinct values from products for the form). Mutations return `{..., recompute: {products, changed, without_supplier}}`.

- [ ] **Step 1: Failing tests**: `test_read_only_cannot_write` (403), `test_create_exception_returns_recompute`, `test_channel_margins_not_editable`, `test_permissions_endpoint_open`.
- [ ] **Step 2–4:** implement, update rate policy, run → PASS.
- [ ] **Step 5: Commit** `feat(margin-rules): Ajuste de márgenes endpoints; channel margins read-only in products`.

### Task 6: Supplier template import

**Files:**
- Create: `app/modules/margin_rules/infrastructure/suppliers_file.py`
- Test: `tests/modules/margin_rules/test_suppliers_file.py`

**Interfaces:** `read_suppliers(filename, content) -> SupplierFileResult(rows: list[SupplierMargin], issues: list[str], conflicts: list[str])`. Reads sheet «Margen Proveedor» if present, else the first sheet. Headers matched by `normalize`: `proveedor`, `margen food service`, `margen mayoristas`, `margen masivo food`, `margen market apartado`, `observacion`; `margen salsamentarias` ignored. Values via `parse_margin`. Repeated code: identical → kept once; different → first row kept and a conflict message `"443: se tomó la primera fila (NUTRIMENTI DE COLOMBIA SAS)"`. Template = same headers + one row per supplier in `commercial_suppliers` with current values.

- [ ] **Step 1: Failing tests** `test_reads_margin_proveedor_sheet` (fractions and points), `test_repeated_code_first_row_wins_with_conflict`, `test_salsamentarias_ignored`, `test_bad_value_is_issue`.
- [ ] **Step 2–4:** implement, run → PASS.
- [ ] **Step 5: Commit** `feat(margin-rules): supplier margins template and import`.

### Task 7: Docs, full checks, PR, UI brief

- [ ] Update `docs/reglas` margin doc (new section «Margen por proveedor y excepciones», priority table, sin configurar), `docs/permissions.md` row, module doc `docs/ajuste-margenes.md`, `README.md` line.
- [ ] Run `ruff format app tests alembic`, `ruff check app tests alembic`, pytest on `tests/modules/margin_rules tests/modules/commercial_masters tests/modules/quotations tests/modules/order_validation tests/modules/supplier_supports tests/modules/business_rules tests/test_rate_policy.py`.
- [ ] Open PR (title English, body Spanish, with results), brief the UI session (contract above + menu group rename «Márgenes y criterios», products master read-only margins with origin, margin template without channel columns).
- [ ] Rollout notes in PR: load the Excel sheet, review the pre-load exceptions list, run recompute, deliver before/after list.
