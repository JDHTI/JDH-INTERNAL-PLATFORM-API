# Reglas de negocio de BI: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a read-only «Reglas de negocio» page that serves `docs/reglas/*.md` (fixed format, live
values from Ajuste de criterios), plus the BI rule documents themselves.

**Architecture:**
- A new API module `business_rules` reads the folder once, parses each document and validates
  its format (a test runs the same validator).
- At request time it replaces `{{…}}` markers with values from `cost_settings`.
- The UI renders the markdown. The UI work goes to the UI session (support-masters) as a brief.

**Tech Stack:** FastAPI, dependency-injector, pytest (API); Next.js, React Query, react-markdown
and remark-gfm (UI).

**Spec:** `docs/superpowers/specs/2026-12-15-reglas-negocio-bi-design.md`

## Global Constraints

- Module key `reglas-negocio`, name «Reglas de negocio», default area `("bi",)`. `read` only.
- Endpoints:
  - `GET /v1/business-rules`
  - `GET /v1/business-rules/{slug}`

  Response fields are in Spanish, as in the spec: `slug`, `titulo`, `resumen`, `modulos`,
  `reglas[{id,titulo}]`, `markdown`, `valores_vigentes`.
- Required fields of a rule: `Qué hace`, `Dónde aplica`, `Desde`. Optional: `Cálculo`,
  `Excepciones`, `Parámetro`, `Ejemplo`, `Pendiente`. Any other label fails.
- Rule heading: `## <título> {#<id>}`. The id matches `^[a-z0-9]+(-[a-z0-9]+)*$` and is unique
  across all documents.
- Front matter keys: `titulo`, `resumen`, `modulos` (inline list), `orden` (int). No PyYAML: it
  is not a declared dependency.
- Forbidden in content:
  - `/v1/`;
  - a backticked identifier with an underscore (`` `[a-z]+_[a-z_]+` ``);
  - a PR reference (`#\d+` not inside `{#…}`).
- Markers:
  - `{{parametro:<key>}}` for every key of `cost_settings.domain.entities.PARAMETERS`;
  - `{{proveedores_liquidacion_completa}}`;
  - `{{sucursales_proveedor}}`.
- Plain Spanish for BI. A formula is checked against the code before it is written.
- Commit messages via file (`git commit -F`), PR title in English, description in Spanish,
  branch `feat/bi-business-rules`.

## Review Focus

- A marker whose value source fails (DB down) must still render with the default plus «(valor
  por defecto)», never a 500. Task 2 pins this.
- An unknown slug must give 404, not 500. A slug with `..` or `/` must not read outside the
  folder. Task 3 pins both.
- A rule whose text contains `{#` inside a formula block must not be taken for a heading. Task 1
  pins it.
- A document must also render without any markers. Task 2 pins it.
- The image must contain `docs/reglas`, or production returns an empty list. Task 4 checks the
  Dockerfile and `.dockerignore`.

---

### Task 1: Document parser and format validator

**Files:**
- Create: `app/modules/business_rules/__init__.py` and the `domain/`, `application/`,
  `infrastructure/`, `presentation/` packages.
- Create: `app/modules/business_rules/domain/document.py`
- Test: `tests/modules/business_rules/test_document.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) RuleRef(id: str, title: str)`
  - `@dataclass(frozen=True) RuleDocument(slug: str, title: str, summary: str, modules: tuple[str, ...], order: int, body: str, rules: tuple[RuleRef, ...])`
  - `parse_document(slug: str, text: str) -> RuleDocument`, which raises
    `RuleFormatError(slug, message)` (a subclass of `ValueError`).
  - `validate_documents(docs: Sequence[RuleDocument], known_modules: Collection[str], known_markers: Collection[str]) -> list[str]`,
    which returns error messages (empty list means valid). It checks:
    - unique ids across documents;
    - required and allowed labels per rule;
    - links `(otro.md#id)` exist;
    - module keys exist;
    - markers are known;
    - forbidden patterns are absent.

- [ ] **Step 1: Write the failing tests.**
  - `test_a_document_is_parsed_with_its_rules`: front matter `titulo: Validador`,
    `modulos: [validador-pedidos]`, `orden: 70` and two `## X {#a}` / `## Y {#b}` rules give
    `rules == (RuleRef("a","X"), RuleRef("b","Y"))`, and `body` has no front matter.
  - `test_a_heading_inside_a_formula_block_is_not_a_rule`: a ```` ```formula ```` block that
    contains `## z {#z}` leaves `rules` at one.
  - `test_missing_front_matter_or_key_is_refused`: raises `RuleFormatError`.
  - `test_validate_reports_each_problem`, one assertion per case:
    - duplicate id;
    - missing `Desde`;
    - unknown label `**Nota:**`;
    - link to `otro.md#nada`;
    - module `no-existe`;
    - marker `{{parametro:nada}}`;
    - `` `quotation_lines` ``;
    - `/v1/x`;
    - `#123`.

    Each must appear in the returned messages. A clean document returns `[]`.
- [ ] **Step 2:** Run `.\.venv\Scripts\python.exe -m pytest tests/modules/business_rules/test_document.py -q`.
  Expected: FAIL (module not found).
- [ ] **Step 3: Implement `document.py`.**
  - A line-based parser that skips fenced blocks when looking for `## ` headings.
  - Labels are read from lines that start with `- **<Label>:**` at the rule's top level.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(business-rules): parse and validate the rule documents`.

### Task 2: Live values for the markers

**Files:**
- Create: `app/modules/business_rules/domain/values.py`
- Create: `app/modules/business_rules/domain/ports.py`
- Create: `app/modules/business_rules/infrastructure/values.py`
- Test: `tests/modules/business_rules/test_values.py`

**Interfaces:**
- Consumes:
  - `CostSettingsService.current() -> CostSettings` (`.value(key)`, `.rules`);
  - `CostSettingsRepository.settlement_suppliers() -> list[SettlementSupplier]`.
- Produces:
  - `@dataclass(frozen=True) RuleValues(parameters: Mapping[str, Decimal], settlement_suppliers: tuple[tuple[str, str | None], ...], branch_rules: tuple[BranchRule, ...], live: bool)`
  - `class RuleValuesSource(Protocol): async def values(self) -> RuleValues`
  - `MARKERS: frozenset[str]`: every `parametro:<key>` plus
    `proveedores_liquidacion_completa` and `sucursales_proveedor`.
  - `render(body: str, values: RuleValues) -> str`
  - `CostSettingsValues(service, repository, defaults: Mapping[str, Decimal])`, which implements
    `RuleValuesSource`. On any exception it returns the defaults with `live=False`.

- [ ] **Step 1: Write the failing tests.**
  - `test_parameters_are_formatted_for_reading`:
    - `incremento_costo_generales` 0.004 → «0,4 %»;
    - `umbral_variacion_listas` 0.01 → «1 %»;
    - `minimo_apoyado_proveedor` 0.13 → «13 %»;
    - `umbral_negociacion` 0.01 → «1 punto».

    Use the unit `margen` when the key is the threshold, which reads in points.
  - `test_suppliers_are_listed_with_code_and_name`: «233 FAMILIA…, 399 UNILEVER…».
  - `test_not_live_values_say_they_are_defaults`: `live=False` appends « (valor por defecto)»
    to each value.
  - `test_every_cost_parameter_has_a_marker`: `{f"parametro:{s.key}" for s in PARAMETERS} <= MARKERS`.
  - `test_a_failing_source_gives_defaults`: the service raises, so `live is False` and the
    parameters equal the defaults.
- [ ] **Step 2:** Run `pytest tests/modules/business_rules/test_values.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Percentages use a comma as decimal separator and drop trailing zeros.
  - The branch rules render as one line per supplier: «NIT nombre: C.O. 001 → sucursal 002;
    resto 001».
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(business-rules): live values of Ajuste de criterios in the documents`.

### Task 3: Service, endpoints, permission and wiring

**Files:**
- Create: `app/modules/business_rules/infrastructure/files.py`, with
  `FolderDocuments(root: Path)` and `async def documents() -> list[RuleDocument]`. It reads
  `*.md` once and caches them; the default root is `<repo>/docs/reglas`.
- Create: `app/modules/business_rules/application/service.py`, with
  `BusinessRulesService(documents, values)`:
  - `async list() -> list[RuleDocument]`, sorted by `(order, title)`;
  - `async get(slug: str) -> tuple[RuleDocument, str, bool]` returns the document, the rendered
    body and `live`. It raises `NotFoundError` for an unknown slug; a slug outside
    `^[a-z0-9-]+$` is unknown.
- Create: `app/modules/business_rules/presentation/router.py`. Gate
  `require_permission("reglas-negocio")` on the router; the response models follow the Global
  Constraints.
- Modify:
  - `app/modules/areas/domain/catalog.py` adds `Module("reglas-negocio", "Reglas de negocio", ("bi",), "Qué hace, dónde aplica y cómo se calcula cada regla de los módulos de BI")`;
  - `app/v1_0/v1_containers.py` adds the providers;
  - `app/v1_0/v1_router.py` uses prefix `/business-rules`.
- Run: `python -m app.core.rate_policy --write`, which updates `docs/rate-limiting.md`.
- Test: `tests/modules/business_rules/test_http.py`, with `REAL_PERMISSION_GATES = True`.

- [ ] **Step 1: Write the failing tests.**
  - `test_the_list_brings_titles_and_rules_in_order`, using a temp folder with two documents.
  - `test_a_document_comes_rendered_without_front_matter`: no `titulo:` in `markdown`, and
    `valores_vigentes` is true.
  - `test_unknown_or_strange_slug_is_404`: `nada` and `..%2Fsecret` both return 404.
  - `test_without_the_module_it_is_403`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement, with the docstrings that `documentation-guideline.md` requires.
- [ ] **Step 4:** Run the new tests and `tests/core` (rate policy). Expected: PASS.
- [ ] **Step 5: Commit** `feat(business-rules): endpoints and permission of Reglas de negocio`.

### Task 4: Packaging and developer docs

**Files:**
- Modify `Dockerfile`: add `COPY docs/reglas ./docs/reglas`.
- Modify `.dockerignore`: add `!docs/reglas`, and `!docs/reglas/**` after `docs`.
- Modify `docs/permissions.md`: catalog row.
- Modify `README.md`: module line.
- Modify `docs/module-guideline.md`: a PR that changes a BI rule updates `docs/reglas/` in the
  same PR.
- Create `docs/business-rules.md`: the technical doc of the module.
- Test: `tests/modules/business_rules/test_packaging.py`.
  - `test_the_image_carries_the_rules`: the Dockerfile has the COPY line and `.dockerignore`
    re-includes `docs/reglas`.

- [ ] **Step 1:** Write the test. **Step 2:** Run it; it fails. **Step 3:** Edit the files.
  **Step 4:** Run it; it passes.
- [ ] **Step 5:** Commit `chore(business-rules): ship docs/reglas in the image and document the module`.

### Task 5: The first four documents

**Files:**
- Create: `docs/reglas/costos-y-margenes.md` (orden 10)
- Create: `docs/reglas/apoyos-proveedores.md` (20)
- Create: `docs/reglas/validador-pedidos.md` (70)
- Create: `docs/reglas/listas-principales.md` (50)
- Test: `tests/modules/business_rules/test_content.py`
  - `test_the_rule_documents_are_valid`: it parses every file of `docs/reglas` and asserts
    `validate_documents(...) == []` with the area catalog keys and `MARKERS`.
  - `test_the_first_documents_exist`: the four slugs are present.

**Content sources and minimum rules per document** (each one verified against the code):
- **costos-y-margenes:**
  - costo efectivo (cotización, inventario, alza pendiente; prioridad en empates);
  - incremento por familia (`{{parametro:incremento_costo_*}}`);
  - costo más alto entre C.O.;
  - margen objetivo por lista, canal y C.O. (C.O. 200 Market, Mayoristas, Masivo Food, por
    canal);
  - Mayorista o Subdistribuidor con vendedor MASIVO FOOD → Mayoristas;
  - margen mínimo = objetivo − umbral de negociación;
  - precio mínimo y óptimo, con su redondeo;
  - margen con apoyo.
- **apoyos-proveedores:**
  - cada tipo de apoyo con su fórmula ($ apoyo = Costo − Precio apoyado × (1 − %MG));
  - mínimo del proveedor (`{{parametro:minimo_apoyado_proveedor}}`);
  - precio óptimo = precio lista − apoyo, with the example of reference 28530;
  - actividades temporales;
  - vigencias.
- **validador-pedidos:**
  - liberación por margen y umbral;
  - recomposición por proveedor (`{{proveedores_liquidacion_completa}}`);
  - tope en el óptimo;
  - actividades temporales;
  - Margen PV contra Margen recompuesto PV.
- **listas-principales:**
  - sube, baja, estable y transición;
  - umbral `{{parametro:umbral_variacion_listas}}`;
  - chip «bajo umbral», which is pending until its PR merges (mark it with `Pendiente`);
  - precio piso;
  - validación y carga;
  - impuesto licor;
  - por asignar.

- [ ] **Step 1:** Write `test_content.py`. **Step 2:** Run it; it fails because the files are
  missing.
- [ ] **Step 3:** Write the four documents. For each formula, open the function it describes
  and check the math.
- [ ] **Step 4:** Run `pytest tests/modules/business_rules -q`. Expected: PASS.
- [ ] **Step 5:** Commit `docs(reglas): costs and margins, supports, order validator and main lists`.

### Task 6: PR 1 of the API

- [ ] Run:
  - `ruff check app tests`;
  - `ruff format --check app tests`;
  - `pytest tests/modules/business_rules tests/modules/areas tests/core -q`.

  Note: the full suite was killed today for low memory; run the touched modules.
- [ ] `git log -1 --oneline`, then push `feat/bi-business-rules` and open the PR with
  `--body-file`: title in English, description in Spanish, with the test results.

### Task 7: UI brief (support-masters session)

- [ ] Write the brief file and send it with `orca orchestration send --to term_baef7b0c-cc33-415a-a26a-eb838bf09426 --type handoff --body-file <file>`.
  It contains:
  - the contract of Task 3;
  - the page layout of the spec (index, search, rule cards, `formula` blocks, anchors with
    «Copiar enlace», notice when `valores_vigentes` is false);
  - the template `{ key: "reglas-negocio", name: "Reglas de negocio", category: "Documentación", icon: BookOpen, permission: "reglas-negocio" }`;
  - the sidebar reclassification table of the spec («Operación» before «Documentación»; the
    new sections Soporte TI, Tesorería, Cartera, Contabilidad and Mercadeo before «Reportes»);
  - `react-markdown` and `remark-gfm`;
  - merge after API PR 1.

### Task 8: PR 2, the remaining nine documents

**Files:** `docs/reglas/`:
- `excepciones-margen.md` (30)
- `liquidacion-apoyos.md` (40)
- `cotizador.md` (45)
- `actualizacion-listas.md` (48)
- `ajuste-criterios.md` (80)
- `presupuesto-comercial.md` (90)
- `maestro-vendedores.md` (95)
- `maestros.md` (100)
- `ventas-margenes.md` (110)

- [ ] Write them on a branch `docs/bi-business-rules-2` from master, after PR 1 merges.
  `test_content.py` already validates them; add their slugs to `test_the_first_documents_exist`
  as `test_every_bi_document_exists`.
- [ ] Run the tests, commit, push and open PR 2. No UI change.
