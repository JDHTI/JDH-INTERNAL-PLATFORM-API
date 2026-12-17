# Búsqueda inteligente de productos: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** un maestro de nombres comerciales por referencia (propuesto por Claude, aprobado por BI
y Abastecimiento) y una carga del listado del cliente en el Cotizador que lo cruza contra el
maestro y agrega las referencias con la cantidad convertida.

**Architecture:**
- El maestro de nombres vive en `app/modules/commercial_masters`, con la tarea `product-names`
  después de `commercial-sync-products`.
- La búsqueda vive en un módulo nuevo, `app/modules/product_matching`: un índice en Postgres
  (`pg_trgm`) y Claude solo para interpretar el listado y desempatar.
- La UI va a la sesión de UI del maestro de productos como brief.

**Tech Stack:** FastAPI, dependency-injector, SQLAlchemy async, Alembic, Redis, `pg_trgm`,
openpyxl, python-docx, SDK oficial `anthropic` (`AsyncAnthropic`, Messages y Message Batches),
pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-busqueda-inteligente-productos-design.md`

## Global Constraints

- **Segundo plano.** El HAProxy corta a los 30 s. `POST` responde 202 y el trabajo vive en Redis
  24 h, con el patrón de `app/modules/supplier_supports/application/bulk_jobs.py`
  (`_start_in_background`, `STALE_AFTER`, `RedisBulkJobStore`). La importación de nombres usa el
  mismo patrón.
- **Sin IA sigue funcionando.** Si la API de Claude falla, se acaban los créditos o está apagada:
  - xlsx, txt, csv y docx se cruzan renglón por renglón solo con la búsqueda local
    (`ai_used: false`); un PDF responde «no disponible por ahora»;
  - la tarea `product-names` termina `partial` y deja las pendientes para la siguiente corrida;
  - una referencia sin nombre comercial se busca con el nombre de SIESA, el lector de
    presentaciones y `peso`.
- **La sincronización nunca pisa lo humano.** `commercial-sync-products` no escribe en los
  nombres; `product-names` nunca cambia un `aprobado` (solo lo marca `desactualizado`). Una
  referencia que se inactiva conserva su nombre.
- **Qué sale hacia Anthropic:** el contenido del listado del cliente y, del maestro, SKU, nombre,
  marca, fabricante, proveedor, categoría, línea, sublínea, peso, volumen, factor y unidad de
  empaque. Nunca costos, precios, márgenes, apoyos ni datos del cliente de la plataforma. El
  archivo no se guarda en disco ni en base de datos.
- **Sin costos ni márgenes** en las respuestas de la búsqueda ni en la vista de nombres, en ningún
  rol.
- **El nombre de SIESA no se toca** ni se reemplaza en las pantallas existentes. El nombre
  comercial se muestra junto a él donde se agregue.
- **Apagado por defecto** (`PRODUCT_NAMES_AI_ENABLED=false`, `PRODUCT_MATCHING_ENABLED=false`).
  La llave va en `ANTHROPIC_API_KEY` del `api.env`, nunca en el repo ni en mensajes entre
  sesiones.
- **Permisos:**
  - Nombres: módulo nuevo `productos-nombres` (skill `modulo-con-permisos`). `manage` (editar,
    aprobar, importar nombres y grupos) para BI y Abastecimiento; `read` para Comercial.
  - Búsqueda: los mismos de editar la cotización (`QuotationService._editable`). No aplica a
    actualizaciones de lista (`kind = 'lista'`).
  - Reporte de calidad y consumo de la API: BI y administradores.
- **Límites:** 10 MB, 500 renglones (igual que `MAX_PASTED_SKUS`), 10 archivos por persona por
  hora y un trabajo abierto por cotización. Importación de nombres: hasta 20.000 filas.
- **`pg_trgm` es obligatorio** para el índice (ya lo crea la `0017`). Sin la extensión, la
  migración falla con un mensaje claro, como la `0063` con PostGIS.
- **SDK de Claude:** antes de escribir código se carga la skill `claude-api` y se leen
  `python/claude-api/README.md`, `tool-use.md` y `batches.md`. No se adivinan firmas.
  - Salida estructurada (`client.messages.parse()` u `output_config.format`); sin `tool_choice`
    forzado, sin `temperature` y sin `budget_tokens`.
  - `output_config.effort` desde configuración (`low`).
  - Se revisa `stop_reason` (`refusal`, `max_tokens`) antes de leer el contenido.
  - Errores con las clases tipadas del SDK; cualquiera degrada al modo sin IA.
  - Las instrucciones fijas van primero y con `cache_control`.
  - Los resultados de un lote se leen por `custom_id`, nunca por posición.
  - Un solo cliente `AsyncAnthropic` por proceso, en `app/app_container.py`.
- **Coordinación con API #222 («Ajuste de márgenes», `0133_margin_rules`):** se fusiona primero; la
  entrega 1 rebasa después y toma `0134`. Este plan no toca el recálculo de márgenes ni
  `MasterSyncService`; solo agrega columnas a la sincronización. Importa
  `commercial_masters.domain.margins.normalize`. El segundo en fusionar regenera
  `app/core/rate_policy` (`python -m app.core.rate_policy --write`).
- **Alembic:** una sola cabeza; número de revisión = el siguiente libre al abrir cada PR
  (`alembic heads` contra una base de pruebas con `DATABASE_URL` fija, nunca la compartida).
- **Git:** mensajes de commit por archivo (`git commit -F`), título del PR en inglés y descripción
  en español, ramas `feat/…`, PR contra `master`, y revisar que el anterior esté fusionado antes de
  apilar.
- **Gasto:** cada corrida contra la API real (muestras, pruebas manuales, evaluación) se aprueba
  antes con el usuario.

## Configuración nueva (`app/core/config.py`)

| Variable | Defecto | Uso |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | vacío | Llave de la organización de Console vinculada al plan Team |
| `PRODUCT_NAMES_AI_ENABLED` | `false` | Enciende las propuestas de Claude en la tarea `product-names` |
| `PRODUCT_NAMES_MODEL` | `claude-haiku-5-5` | Modelo de las propuestas (se compara con `claude-sonnet-5-5` en la muestra) |
| `PRODUCT_NAMES_BATCH_THRESHOLD` | `200` | Hasta cuántas pendientes se proponen con llamadas directas; más, por Batch API |
| `PRODUCT_NAMES_WAIT_MINUTES` | `60` | Cuánto espera la tarea un lote antes de dejarlo para la siguiente corrida |
| `PRODUCT_MATCHING_ENABLED` | `false` | Enciende la carga de listados en el Cotizador |
| `PRODUCT_MATCHING_MODEL` | `claude-haiku-5-5` | Modelo de interpretación y desempate |
| `PRODUCT_MATCHING_EFFORT` | `low` | Esfuerzo del modelo |
| `PRODUCT_MATCHING_AI_TIMEOUT_SECONDS` | `60` | Tiempo por llamada |
| `PRODUCT_MATCHING_MAX_UPLOAD_MB` | `10` | Tamaño máximo del archivo |
| `PRODUCT_MATCHING_MAX_ITEMS` | `500` | Renglones máximos |
| `PRODUCT_MATCHING_CANDIDATES` | `8` | Candidatos por renglón |
| `PRODUCT_MATCHING_POPULARITY_MONTHS` | `6` | Ventana de la popularidad |
| `PRODUCT_MATCHING_UPLOADS_PER_HOUR` | `10` | Archivos por persona por hora |

## Contrato de la API

Decimales como texto, igual que el resto de la plataforma.

**Maestro de nombres** (`/api/v1/commercial/product-names`, módulo `productos-nombres`):

| Método y ruta | Uso |
| --- | --- |
| `GET /product-names` | `q`, `status` (`sin_nombre`, `borrador`, `aprobado`, `desactualizado`), `line`, `commercial_supplier_code`, `has_warnings`, `top` (solo las N más vendidas), `order` (`ventas` por defecto, `sku`), `page`, `size` (≤ 100). Cada fila: `{sku, siesa_name, commercial_name, status, status_label, proposal, segments: {product, brand, presentation, specification}, warnings, popularity_rank, is_promotion, approved_by, approved_at, updated_at}`. `proposal` es la propuesta nueva de un `desactualizado` |
| `GET /product-names/summary` | Conteos por estado, en total y entre las 2.000 más vendidas |
| `PUT /product-names/{sku}` | `{commercial_name, approve: bool}`. Valida la gramática (422 con el motivo en español); con `approve` queda `aprobado`, si no, `borrador` |
| `POST /product-names/approve` | `{skus: [...]}` hasta 500: aprueba los borradores tal cual. Los que no cumplen la gramática vuelven en `skipped` |
| `POST /product-names/{sku}/propose` | Pide a Claude una propuesta nueva para una referencia (la deja al lado; no reemplaza un aprobado) |
| `GET /product-names/{sku}/history` | Cambios: valor anterior y nuevo, estado, quién, cuándo y origen (`ia`, `persona`, `importacion`, `sincronizacion`) |
| `GET /product-names/export.xlsx` | Con los mismos filtros: SKU, nombre SIESA, nombre comercial, segmentos, estado, aprobado por y fecha. Es la entrega para la iniciativa de SIESA |
| `POST /product-names/import` | xlsx con `SKU` y `Nombre comercial` (y opcional `Aprobar`). Simulación por defecto; `apply=true` escribe. 202 con trabajo en segundo plano; el reporte dice cuántos cambian, cuántos fallan la gramática y por qué |
| `POST /product-names/catalog-groups/import` | CSV del catálogo web con `producto_key`, `sku`, `categoria`, `subcategoria`, `grupo`, `source`, `confidence`, `locked`, `needs_review`. Reemplaza la tabla completa en una transacción. Simulación por defecto; `apply=true` escribe. Responde `{rows, matched, unknown_keys, without_group}` |
| `GET /product-names/permissions` | `{can_read, can_manage}` |

**Búsqueda del listado** (`/api/v1/quotations/{id}/product-matches`):

| Método y ruta | Uso |
| --- | --- |
| `POST …/product-matches` | `multipart/form-data` con `file` (`.xlsx`, `.txt`, `.csv`, `.docx`, `.pdf`) o `text`. 202 `{job_id, status}`. 403 si no puede editar la cotización; 409 si la cotización no se edita, si ya hay un trabajo abierto o si la función está apagada; 422 si el archivo está vacío, es muy grande o no es de un tipo admitido (`.xls` y `.doc`: «guárdalo como .xlsx o .docx»); 429 por el límite por hora |
| `GET …/product-matches/{job_id}` | El trabajo y, cuando termina, sus renglones. 404 si no existe, venció (24 h) o es de otra persona |
| `POST …/product-matches/{job_id}/apply` | `{version, choices: [{n, sku, quantity?}]}`. `quantity` en unidades de inventario (la UI parte de `inventory_quantity`). Agrega con su cantidad y guarda las equivalencias. Responde la cotización con `import_result`. 409 por versión; 422 si ninguna elección sirve |
| `GET /quotations/permissions` | Suma `can_match_products: bool` |

**Administración** (`/api/v1/product-matching`):

| Método y ruta | Uso |
| --- | --- |
| `GET /usage?month=AAAA-MM` | Administradores: listados, renglones, propuestas de nombres, tokens y costo estimado del mes |
| `GET /master-quality.xlsx` | BI y administradores: peso o empaque que no cuadran con el nombre, marca que contradice el nombre, duplicados y referencias sin presentación. Solo lista; no cambia nada en SIESA |

Trabajo de búsqueda (`GET`):

```
{job_id: uuid, status: "procesando" | "terminada" | "fallida", status_label: str,
 filename: str, created_at: datetime, finished_at: datetime | null, error: str | null,
 ai_used: bool,
 summary: {total: int, exacta: int, sugerida: int, opciones: int, sin_coincidencia: int},
 items: [{
   n: int, raw: str, product: str, brand: str | null,
   requested_size: {amount: str, unit: "g" | "ml" | "und" | "m"} | null, size_label: str | null,
   quantity: str | null, quantity_unit: str | null,
   status: "exacta" | "sugerida" | "opciones" | "sin_coincidencia", status_label: str,
   suggested_sku: str | null, confidence: "alta" | "media" | "baja" | null, reason: str | null,
   source: "codigo" | "equivalencia" | "busqueda" | "ia",
   already_in_quotation: bool,
   candidates: [{
     sku: str, description: str, commercial_name: str | null, name_status: str,
     brand: str | null, manufacturer: str | null, supplier_name: str | null,
     unit: str | null, unit_size_label: str | null,
     pack_factor: str | null, pack_label: str | null,
     match_level: "unidad" | "empaque" | "pieza" | "cercana",
     inventory_quantity: str | null, conversion_label: str | null,
     popularity_rank: int | null, score: str,
     flags: ["otra_marca" | "otra_presentacion" | "por_empaque" | "por_pieza" |
             "sin_venta_reciente" | "promocion" | "revisar_datos"]}]
 }]}
```

En `apply`, `sku` es un candidato del renglón o cualquier referencia activa que el asesor buscó a
mano; `null`, u omitir el renglón, lo descarta. Un renglón `sin_coincidencia` se cotiza con el
diálogo que ya existe de «producto solo para cotización», con el texto del cliente ya escrito.

## Review Focus

- Un nombre `aprobado` nunca cambia por una tarea: si SIESA cambia, queda `desactualizado` con la
  propuesta al lado. Entrega 1.
- La sincronización de productos no borra ni cambia nombres, tampoco al inactivar. Entrega 1.
- El validador rechaza códigos, abreviaturas prohibidas, más de 4 segmentos, unidades no
  permitidas y más de 100 caracteres, y acepta «2,5 kg». Entrega 1.
- Un lote de propuestas interrumpido no se pierde ni se paga dos veces: se guarda su id y la
  siguiente corrida lo recoge. Entrega 1.
- «70x90», «Cal1.8» y «25x25x200u» no se leen como presentación. Entrega 1.
- «x25kg» de azúcar ofrece el bulto (`unidad`) y la caja de 25 × 1 kg (`empaque`, ×25); «x5kg» no
  es `exacta` con «x5Lb». Entregas 2 y 6.
- «Mestre» encuentra `Aceite Mestre Girasol x5000cc` aunque su marca sea GIRASOLI. Entrega 2.
- Un renglón sin marca nunca propone primero un producto sin venta reciente o promocional si hay
  uno vendido, ni cruza de grupo del catálogo. Entrega 2.
- Una referencia sin nombre comercial o sin grupo se sigue encontrando. Entrega 2.
- Un SKU devuelto por Claude que no estaba entre los candidatos se descarta. Entrega 3.
- Claude caído, sin créditos o con `refusal`: el trabajo termina con `ai_used: false`, nunca con
  500 ni `fallida` (salvo PDF). Entrega 3.
- `apply` con la versión vieja responde 409 y no guarda equivalencias. Entrega 4.
- Dos asesores eligen SKU distintos para el mismo texto: gana el más confirmado y ninguno se
  pierde. Entrega 4.
- El trabajo de otra persona responde 404, no 403. Entrega 4.
- Ningún campo de costo, margen o apoyo aparece en la respuesta ni en lo que se envía a Anthropic.
  Entregas 1, 3 y 4 (prueba que inspecciona el cuerpo enviado al doble).
- El índice se reconstruye sin dejar la búsqueda vacía a medias (tabla nueva y cambio en una
  transacción). Entrega 2.

---

### Entrega 1: maestro de nombres (rama `feat/product-names`)

Deja cada referencia activa con un nombre comercial propuesto, el flujo de revisión, el grupo del
catálogo y la exportación para SIESA. Sirve por sí sola, aunque la búsqueda no exista todavía.

**Files:**
- Modificar la sincronización: `app/modules/commercial_masters/infrastructure/dwh_source.py`
  (`_PRODUCT_COLUMNS` + `peso`, `volumen`, `peso_empaque`, `unidad_empaque_id`,
  `descripcion_corta`), `application/mapping.py` (`product_row`), `infrastructure/models.py`
  (`ProductModel`: `weight_kg Numeric(14,4)`, `volume_m3 Numeric(14,6)`,
  `pack_weight_kg Numeric(14,4)`, `pack_unit String(10)`, `short_code Text`) y
  `domain/entities.py` (campos opcionales al final).
- Crear en `app/modules/commercial_masters`:
  - `domain/units.py` (unidades, libra, cc), `domain/presentation.py` (lector de respaldo del
    nombre de SIESA), `domain/product_names.py` (gramática, validador, estados, huella, avisos de
    calidad), `domain/name_prompts.py`;
  - `application/product_names.py` (listar, editar, aprobar, historial, exportar, importar) y
    `application/name_proposals.py` (la tarea);
  - `infrastructure/product_names_repository.py`, `infrastructure/claude_namer.py` (llamadas
    directas y Batch API), `infrastructure/product_names_file.py` (exportar e importar xlsx),
    `infrastructure/catalog_groups_file.py` (CSV del catálogo);
  - `presentation/product_names_router.py`.
- Crear `alembic/versions/<n>_product_names.py`: columnas nuevas de `products`; tablas
  `product_names`, `product_name_changes`, `product_name_batches` y `product_catalog_groups`; el
  módulo `productos-nombres` con sus permisos por defecto.
- Modificar `pyproject.toml` y `poetry.lock` (`anthropic`), `app/app_container.py` (cliente
  `AsyncAnthropic`), `app/v1_0/v1_containers.py`, `app/v1_0/v1_router.py`, `app/core/config.py`,
  `app/modules/areas/domain/catalog.py`, `app/modules/jobs/domain/registry.py` e
  `infrastructure/handlers.py` (tarea `product-names`). En
  `commercial_masters/presentation/router.py`, solo `commercial_name` y `name_status` en
  `ProductResponse`.
- Documentos: `docs/nombres-productos.md` (nuevo), `docs/jobs.md`, `docs/permissions.md`.
- Pruebas en `tests/modules/commercial_masters/`: `test_units.py`, `test_presentation.py`,
  `test_product_names.py` (gramática y estados), `test_name_proposals.py`,
  `test_claude_namer.py` (cliente doble), `test_product_names_router.py`,
  `test_product_names_file.py`, `test_catalog_groups_file.py`, y la de la sincronización con las
  columnas nuevas. Ninguna prueba llama a la API real.

**Interfaces:**
- `Size(amount: Decimal, unit: Literal["g", "ml", "und", "m"])` y
  `normalize_size(amount, unit_text) -> Size | None`.
- `parse_presentation(name: str) -> ParsedPresentation(content: Size | None, pieces: int, specification: tuple[str, ...])`:
  lector de respaldo del nombre de SIESA. Reconoce «xkg», «xlb», «xPar Kl» (1 kg), «6ux2.5kg» y
  «Tubipakx200x5g»; deja en `specification` los pares de medidas, los calibres y las tallas.
- `parse_commercial_name(text: str) -> CommercialName(product, brand, container, content: Size | None, pieces: int, specification: str | None)`
  y `validate_commercial_name(text: str) -> list[str]` (motivos en español; vacía = válido).
- `@dataclass(frozen=True) ProductName(sku, status, commercial_name, proposal, parsed: CommercialName, product_type, variant, synonyms, codes, is_promotion, warnings, source_hash, model, approved_by, approved_at, updated_by, updated_at)`.
- `source_hash(product) -> str`: huella del nombre, marca, fabricante, proveedor, peso, factor y
  unidad de empaque, más `NAMES_VERSION`.
- `quality_warnings(name, product) -> tuple[str, ...]`: `peso_no_cuadra`, `empaque_no_cuadra`,
  `marca_contradice`, `sin_presentacion`. Peso con 15 % de tolerancia, solo para contenidos en g;
  los líquidos solo si la diferencia pasa de 3 veces.
- Puerto `NameProposer`:
  - `propose(products: Sequence[ProductInput]) -> list[Proposal]` (directo, lotes de 50);
  - `submit_batch(products) -> str` (`custom_id` = SKU);
  - `collect_batch(batch_id) -> BatchOutcome(status, proposals, failed)`;
  - `Proposal(sku, commercial_name, product_type, variant, synonyms, codes, is_promotion)`.
- `NameProposalService.run() -> NamesReport(pending, proposed, invalid, failed, outdated, batch_id)`:
  1. recoge un lote abierto si hay;
  2. calcula pendientes: activas `sin_nombre`, `borrador` con huella distinta y `aprobado` con
     huella distinta (estos pasan a `desactualizado`);
  3. hasta `PRODUCT_NAMES_BATCH_THRESHOLD`, llamadas directas; más, un lote que espera hasta
     `PRODUCT_NAMES_WAIT_MINUTES`;
  4. una propuesta que no pasa el validador se reintenta una vez con el motivo; si vuelve a fallar,
     queda `borrador` con el aviso `gramatica_invalida`.
- `ProductNamesService`: `list`, `summary`, `update(principal, sku, text, approve)`,
  `approve(principal, skus)`, `propose_one`, `history`, `export(filters) -> bytes`,
  `import_file(principal, content, apply) -> ImportReport` (patrón de trabajos en Redis) e
  `import_catalog_groups(principal, content, apply) -> GroupsReport`.
- Para otros módulos: `ProductNamesService.for_search() -> AsyncIterator[SearchableProduct]`
  (producto + nombre vigente + segmentos + grupo del catálogo + avisos), que usa el índice de la
  entrega 2.

**Tablas:**
- `product_names`: `sku` (PK), `product_id` (FK a `products`, borrado en cascada), `status`,
  `commercial_name`, `proposal`, `product_type`, `variant`, `brand`, `container`,
  `content_amount numeric(14,3)`, `content_unit varchar(3)`, `pieces int`, `specification`,
  `synonyms text[]`, `codes text[]`, `is_promotion bool`, `warnings text[]`, `source_hash`,
  `model`, `approved_by`, `approved_at`, `updated_by`, `updated_at`, `created_at`.
- `product_name_changes`: `id`, `sku`, `old_name`, `new_name`, `old_status`, `new_status`,
  `origin` (`ia`, `persona`, `importacion`, `sincronizacion`), `changed_by`, `changed_at`.
- `product_name_batches`: `id` (id del lote de Anthropic), `submitted_at`, `items`, `status`,
  `collected_at`, `input_tokens`, `output_tokens`.
- `product_catalog_groups`: `producto_key` (PK), `sku`, `category`, `subcategory`, `group_name`,
  `source`, `confidence`, `locked bool`, `needs_review bool`, `imported_at`, `imported_by`. Se
  reemplaza completa en cada importación.

**Instrucción a Claude** (`domain/name_prompts.py`, fija y cacheada):
- La gramática, la tabla de ejemplos del spec y la lista de abreviaturas reales (Bl, Bca, Blanc,
  Blnc, Negr, Serv., Ph, Rpto, Prom, Est, Vid, Pet, Lat, Bs, Doyp, C/, S/, Und/u, xkl, xPar Kl).
- Lee el nombre de SIESA con sus columnas y el grupo del catálogo; nunca inventa datos que no
  estén ahí. Si no puede leer la presentación, escribe `unidad` y lo avisa.
- La marca es la que se lee en el nombre, aunque difiera de la columna `marca`.
- `product_type` es un nivel más fino dentro del grupo del catálogo.
- `synonyms`: de 3 a 6 formas en que un cliente pediría el producto.

**Costo estimado** (no medido): 9.710 referencias en lotes de 50 con Haiku 5.5 por Batch API, unos
0,4 USD la carga completa; con Sonnet 5.5, unos 8 USD. Después solo lo nuevo o cambiado, unas
decenas al día.

- [ ] Sincronización: pruebas y cambio de columnas; migración de `products`; correr
      `commercial-sync-products` en local y comprobar las columnas llenas.
- [ ] Pruebas de `normalize_size` y `parse_presentation` con nombres reales: los de la tabla de tres
      niveles del spec, «Arroz Caribe xlb», «Azucar Manuelita Morena xkl», «Panela … xPar Kl»,
      «Aceite Mestre Oleo x 3000cc», «Aceite Olivetto Extravirg Suave x1.000», «Toalla Mano Nat
      Roll 6ux100m 73689», «Guante Nitrilo Negro C6 TL x100u» y «Serv. Nat Milk Shake
      25x25x200uFSC201512».
- [ ] Pruebas de la gramática: los ocho ejemplos válidos del spec y los rechazos (código, «Prom»,
      «Bca», cinco segmentos, «5kg» sin espacio, unidad no permitida, más de 100 caracteres).
- [ ] Pruebas de estados: `sin_nombre` → `borrador` → `aprobado` → `desactualizado`; un aprobado
      nunca cambia por la tarea; editar un borrador; aprobar en lote.
- [ ] Pruebas de `quality_warnings` con los casos medidos (`Salsa Bufalo Zafran Doyx1kg`,
      `Harina Tres Castillos 6x2.5kg`, `Aceite Mestre Girasol x5000cc`).
- [ ] Implementar el dominio, la migración de tablas (subir y bajar en la base de pruebas) y el
      repositorio.
- [ ] Leer la skill `claude-api` (README de Python, `tool-use.md`, `batches.md`) y escribir
      `ClaudeNamer` con el cliente doble: respuesta buena, `refusal`, `max_tokens` (parte el
      lote), resultado `errored` o `expired` (queda pendiente), y que lo enviado no trae costos.
- [ ] `NameProposalService` y la tarea `product-names` después de `commercial-sync-products`.
- [ ] Servicio, router y archivo xlsx (exportar e importar con simulación), con el módulo
      `productos-nombres` y sus pruebas de permisos (skill `modulo-con-permisos`).
- [ ] Importación del CSV de grupos del catálogo: lector con pruebas (columnas, llave desconocida,
      fila sin grupo, archivo vacío), reemplazo en una transacción y el grupo como contexto de la
      propuesta. Probar con un CSV real pedido al catálogo web.
- [ ] Muestra con la llave real (aprobada antes): 200 referencias, 100 de las más vendidas y 100
      del resto, con Haiku y Sonnet; revisar a mano 50 y anotar aciertos, gramática válida y
      costo en el PR.
- [ ] Confirmar que API #222 está fusionado, rebasar y tomar la siguiente migración.
- [ ] Documentos. Lint, pruebas, PR. Brief a la sesión de UI del maestro de productos.

### Entrega 2: índice y búsqueda local (rama `feat/product-search-index`)

**Files:**
- Crear `app/modules/product_matching/` con `domain/text.py`, `domain/entities.py`,
  `domain/scoring.py`, `domain/rules.py`, `domain/ports.py`,
  `infrastructure/index_repository.py`, `infrastructure/catalog_gateway.py` (adaptador sobre
  `ProductNamesService.for_search()` y el servicio de ventas) y `application/index_builder.py`.
- Crear `alembic/versions/<n>_product_search_index.py`.
- Modificar el registro de tareas (`product-search-index`, después de `product-names` y
  `sales-margins-sync`) y `app/v1_0/v1_containers.py`; en `app/modules/sales`, exponer
  `line_counts(months)` (líneas de factura por referencia, sin descuentos) si no existe.
- Pruebas: `test_text.py`, `test_scoring.py`, `test_index_builder.py`, `fakes.py`.

**Interfaces:**
- `normalize(text: str) -> str`: parte de `commercial_masters.domain.margins.normalize` (tildes,
  mayúsculas, espacios) y además separa palabras pegadas («TrofeoPetx1Lt» → «trofeo pet x1lt»),
  expande abreviaturas conocidas y quita códigos.
- `RequestedItem(n, raw, product, brand, size: Size | None, quantity, quantity_unit, search_terms)`.
- `Candidate(sku, description, commercial_name, name_status, brand_text, group_name, size: IndexedSize, pack_factor, unit, popularity_rank, is_promotion, warnings, text_similarity)`,
  con `IndexedSize(content, pieces, unit_total, pack_total, specification)`.
- `match_size(requested: Size, size: IndexedSize) -> SizeMatch(level, inventory_factor)`.
- `rank(item, candidates) -> list[ScoredCandidate]` y `decide(item, ranked) -> Decision`
  (`exacta`, `dudosa`, `sin_coincidencia`).
- `convert(quantity, quantity_unit, match) -> tuple[Decimal | None, str | None]`; `KL` recibe kg.
- Puerto `ProductIndex`: `search(items, limit) -> dict[int, list[Candidate]]`,
  `by_codes(codes) -> dict[str, Candidate]` (SKU, barras, `short_code`, `supplier_sku` y códigos
  detectados), `brands() -> frozenset[str]`,
  `nearest_sizes(product_type, brand) -> list[Candidate]`.
- `IndexBuilder.rebuild() -> IndexReport(products, named, approved, grouped, with_size, with_sales, seconds)`.

**Tabla `product_search_index`** (solo activas): `product_id` (PK), `sku`, `description_text`
(nombre de SIESA normalizado), `name_text` (nombre comercial vigente + tipo + variante +
sinónimos), `brand_text` (marca del nombre comercial + marca + fabricante + proveedor),
`search_text` (todo, más categoría y línea), `group_name`, `codes text[]`, `content_amount`,
`content_unit`, `pieces`, `unit_total_amount`, `pack_factor`, `pack_total_amount`, `size_unit`,
`inventory_unit`, `is_promotion`, `warnings text[]`, `name_status`, `sales_lines int`,
`popularity_rank int` (1 = el más vendido; nulo = sin venta en la ventana), `rebuilt_at`. Índices
GIN `gin_trgm_ops` en `name_text`, `brand_text` y `search_text`; GIN en `codes`; btree en
`group_name`, `(size_unit, unit_total_amount)` y `(size_unit, pack_total_amount)`.

**Puntaje inicial** (constantes en `domain/rules.py`; se calibran en la entrega 5):

| El renglón trae | Texto | Marca | Presentación | Popularidad |
| --- | --- | --- | --- | --- |
| marca y presentación | 0,50 | 0,20 | 0,20 | 0,10 |
| solo presentación | 0,50 | – | 0,25 | 0,25 |
| solo marca | 0,55 | 0,25 | – | 0,20 |
| ninguna | 0,60 | – | – | 0,40 |

- Presentación: `unidad` y `empaque` puntúan completo, `pieza` la mitad y `cercana` cero.
- `promocion` y `revisar_datos` restan 0,05; `sin_venta_reciente`, 0,10.
- `exacta` sin IA: puntaje ≥ 0,85, ventaja ≥ 0,10 sobre el segundo, marca y presentación coinciden
  si el renglón las trae, y el candidato no tiene avisos de calidad.

- [ ] Pruebas de `normalize` con nombres reales.
- [ ] Pruebas de `match_size` y `convert`: arroz x25kg contra x1kg factor 25 (empaque, ×25), azúcar
      x25kg contra el bulto (unidad) y la caja (empaque), x5kg contra x5Lb (cercana), harina
      6x2.5kg (unidad de 15 kg, pieza de 2,5 kg), papel por metros, panela por kilo.
- [ ] Pruebas de `rank` y `decide`: con marca (también Mestre), sin marca (gana el más vendido),
      grupo distinto (no cruza), promoción, variante, sin venta reciente, empate, avisos de
      calidad, sin nombre comercial, sin grupo.
- [ ] Implementar `text.py`, `scoring.py` y `rules.py`.
- [ ] Modelo y migración; subir y bajar en la base de pruebas.
- [ ] `index_repository.py` y `catalog_gateway.py`: reconstrucción y búsqueda con
      `word_similarity`, una consulta por lote de renglones; `EXPLAIN` para confirmar el índice.
- [ ] Probar en local con la base real: «arroz x25kg», «azúcar x5kg», «azúcar x25kg», «aceite de
      oliva», «aceite mestre», «papel higiénico jumbo», «bolsa de basura negra 70x90»,
      «servilleta», «guantes de nitrilo talla L».
- [ ] `docs/jobs.md`. Lint, pruebas, PR.

### Entrega 3: lectura del listado y Claude (rama `feat/product-matching-claude`)

**Files:**
- Modificar `pyproject.toml` (`python-docx`) y `poetry.lock`.
- Crear `infrastructure/readers.py`, `infrastructure/claude_interpreter.py`,
  `domain/local_interpreter.py`, `domain/prompts.py` y `application/pipeline.py`.
- Pruebas: `test_readers.py`, `test_local_interpreter.py`, `test_pipeline.py`,
  `test_claude_interpreter.py` (cliente doble).

**Interfaces:**
- `read_document(filename: str, content: bytes) -> Document`, con
  `Document(kind: Literal["lines", "pdf"], lines: tuple[str, ...], pdf: bytes | None)`. Excel:
  cada fila es un renglón con sus celdas unidas por « | »; todas las hojas con datos.
- Puerto `ListInterpreter`:
  - `extract(document) -> Extraction(items: list[RequestedItem], usage: Usage)`;
  - `choose(pending: Sequence[tuple[RequestedItem, Sequence[Candidate]]]) -> Choices(choices: list[Choice], usage: Usage)`;
  - `Choice(n: int, sku: str | None, alternatives: tuple[str, ...], confidence: str, reason: str)`;
  - `Usage(input_tokens, output_tokens, cache_read_tokens, calls)`;
  - lanza `InterpreterUnavailable` ante cualquier fallo (red, 401, 429, créditos, `refusal`).
- `ClaudeInterpreter(client, model, effort, timeout)` y `LocalInterpreter(brands)`.
- `MatchingPipeline.run(document) -> MatchOutcome(items: list[MatchedItem], ai_used: bool, usage: Usage)`:
  atajos → `extract` → `search` → `decide` → `choose` solo para los dudosos → validación →
  `convert`.

**Instrucciones a Claude** (fijas y cacheadas):
- `extract`: un renglón por producto pedido; ignora encabezados, totales, precios y datos del
  cliente; conserva `raw`; separa marca de producto; distingue la presentación («x25kg») de la
  cantidad pedida y su unidad («10 bultos»); normaliza a g, ml, und o m (1 lb = 500 g); traduce a
  español si viene en otro idioma; da hasta 3 términos de búsqueda con el vocabulario de los
  nombres comerciales.
- `choose`: las reglas del cruce y la tabla de tres niveles; elige solo entre los SKU dados;
  prefiere `unidad`, luego `empaque`; `sku` nulo si ninguno sirve; motivo de máximo 120
  caracteres, en español y sin datos internos. Los candidatos se envían con su nombre comercial
  vigente.

- [ ] Lectores con pruebas: xlsx de varias hojas, txt con tabuladores, csv, docx con tabla, tipo no
      admitido, archivo vacío, más de 500 renglones.
- [ ] `LocalInterpreter` con pruebas («10 bultos arroz x25kg», «Azúcar x5kg», «aceite oliva»).
- [ ] `ClaudeInterpreter` con el cliente doble: respuesta buena, `refusal`, `max_tokens`, error de
      red, 429, y que lo enviado no trae costos ni márgenes.
- [ ] `MatchingPipeline` con pruebas: atajos por código, `exacta` sin llamar a `choose`, SKU
      inventado descartado, intérprete caído → modo local, conversión de cantidades.
- [ ] Prueba manual con la llave real (aprobada antes): un Excel y un PDF de ejemplo; tokens y
      segundos en el PR.
- [ ] Lint, pruebas, PR.

### Entrega 4: integración con el Cotizador (rama `feat/quotation-product-matches`)

**Files:**
- Crear `application/service.py` (`ProductMatchingService`), `application/jobs.py`,
  `infrastructure/job_store.py` (Redis), `infrastructure/alias_repository.py`,
  `infrastructure/run_repository.py`, `infrastructure/quotation_gateway.py` y
  `presentation/router.py` (búsqueda, consumo y reporte de calidad).
- Crear `alembic/versions/<n>_product_match_aliases.py` (tablas `product_match_aliases` y
  `product_match_runs`).
- Modificar `app/modules/quotations/application/service.py` (`add_lines` acepta cantidades),
  `app/modules/quotations/presentation/router.py` (`can_match_products`),
  `app/modules/quotations/domain/manual.py` y `domain/catalog.py`.
- Crear `docs/busqueda-inteligente-productos.md`; modificar `docs/cotizador.md` y
  `docs/reglas/cotizador.md` (ficha con «Qué hace», «Dónde aplica», «Desde»).
- Pruebas: `test_service.py`, `test_router.py`, `test_aliases.py`, y la del cotizador para las
  cantidades.

**Interfaces:**
- `QuotationService.add_lines(principal, quotation_id, version, values, *, quantities: Mapping[str, Decimal] | None = None)`:
  misma transacción y un solo aumento de versión; sin `quantities` se comporta igual que hoy.
- `ProductMatchingService.submit(principal, quotation_id, filename, content, text) -> MatchJob`,
  `.get(principal, quotation_id, job_id) -> MatchJob` y
  `.apply(principal, quotation_id, job_id, version, choices) -> tuple[QuotationDetail, ImportResult]`.
- Puerto `QuotationGateway` (adaptador sobre `QuotationService`): `ensure_editable`, `skus`, `add`.
- Puerto `AliasStore`: `lookup(keys) -> dict[str, str]` y `confirm(pairs, by)`.

**Tablas:**
- `product_match_aliases`: `id`, `alias_key` (producto + marca + presentación pedida,
  normalizados), `sku`, `match_level`, `confirmations int`, `last_confirmed_by`,
  `last_confirmed_at`; único `(alias_key, sku)`. Generales, no por cliente.
- `product_match_runs`: `id`, `quotation_id`, `created_by`, `created_at`, `finished_at`, `status`,
  `file_type`, `size_bytes`, `items`, `exact`, `suggested`, `options`, `unmatched`, `ai_used`,
  `model`, `ai_calls`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `applied_at`,
  `applied_items`. Sin nombre de archivo ni contenido.

- [ ] Prueba y cambio de `add_lines` con cantidades (una versión, una transacción).
- [ ] Migración de las dos tablas; subir y bajar en la base de pruebas.
- [ ] `AliasStore` con pruebas: llave nueva, segunda confirmación, dos SKU para una llave, SKU que
      quedó inactivo.
- [ ] `MatchJob`, almacén en Redis, y `submit` / `get` siguiendo `bulk_jobs.py`.
- [ ] `apply`: valida versión y elecciones, agrega con cantidades, guarda equivalencias y marca la
      corrida.
- [ ] Router con el contrato, límite por hora con el mecanismo de `docs/rate-limiting.md`,
      `can_match_products`, `GET /product-matching/usage` y `master-quality.xlsx`.
- [ ] Pruebas del router: 202, 403, 404 de trabajo ajeno, 409 por versión y por trabajo abierto,
      422, 429 y función apagada.
- [ ] Documentos, ficha de reglas (pasa `tests/modules/business_rules/test_content.py`) y manual
      del asesor.
- [ ] Punta a punta en local: cliente temporal, cotización vacía, subir Excel y PDF con «10 bultos
      arroz x25kg», «azúcar x5kg» y «aceite mestre», aplicar y revisar líneas y cantidades; subir
      el mismo archivo otra vez y comprobar que resuelve por equivalencia sin llamar a Claude.
- [ ] Lint, pruebas, PR. Brief a la sesión de UI con el número del PR y el contrato.

### Entrega 5: evaluación antes de encender (rama `chore/product-matching-eval`)

- Crear `scripts/evaluate_product_matching.py` y `tests/modules/product_matching/golden/` con 3 a
  5 listados reales (sin el nombre del cliente) y su respuesta esperada (SKU, nivel y cantidad por
  renglón).
- Casos difíciles obligatorios: bultos y cajas, x5kg contra x5Lb, papeles por metro, bolsas con
  medidas, guantes por talla, marca contradictoria (Mestre, Wypall), promociones y variantes,
  productos por kilo y un PDF escaneado.

- [ ] Medir, sin IA, cuántas veces el SKU correcto está entre los 8 candidatos, con los nombres en
      borrador y con los aprobados hasta ese momento. Meta: ≥ 95 %. Si no llega por sinónimos, se
      evalúa agregar vectores (fuera de este plan).
- [ ] Medir con `claude-haiku-5-5` el acierto del primero (meta: ≥ 85 %) y de la cantidad
      convertida (meta: ≥ 95 % de los acertados). Comparar una vez con `claude-sonnet-5-5`.
- [ ] Anotar costo y segundos por archivo. Estimado con Haiku 5.5: menos de 0,02 USD por archivo de
      100 renglones.
- [ ] Fijar los umbrales de `domain/rules.py` con los resultados y dejarlos en el documento.

### Entrega 6: UI (repo `JDH-INTERNAL-PLATFORM`, por brief)

La UI del maestro de productos la lleva una sola sesión de UI: recibe el brief cuando existe el PR
de API, trabaja en una rama aparte desde master y su PR se fusiona después del de API. La vista
comercial nunca muestra costos: «Nombres» no trae costo ni margen en ningún rol.

**Maestro de nombres** (pestaña «Nombres» en el maestro de productos, módulo
`productos-nombres`):
- Tabla ordenada por ventas: SKU, nombre de SIESA, nombre comercial, estado y avisos. Filtros por
  estado, línea, proveedor, con avisos y «solo las 2.000 más vendidas». Contador de avance.
- Edición en línea con la validación de la gramática (mensaje del API), aprobar una o varias, ver
  la propuesta al lado en un `desactualizado`, pedir otra propuesta e historial.
- Exportar e importar el Excel (simulación primero) e importar el CSV de grupos del catálogo.

**Cotizador:**
- Botón «Cargar listado del cliente» cuando `can_match_products`.
- Subir archivo o pegar texto; pantalla de espera que consulta el trabajo.
- Tabla de revisión: texto del cliente, estado, referencia sugerida con el nombre comercial y el de
  SIESA, opciones con sus marcas (`por_empaque`, `otra_presentacion`, `otra_marca`, `promocion`,
  `revisar_datos`, `sin_venta_reciente`), la conversión explicada, cantidad editable en unidades
  de inventario y buscador manual.
- «Agregar a la cotización» llama a `apply`; los `sin_coincidencia` abren el diálogo de producto
  solo para cotización con el texto ya escrito. Aviso cuando `ai_used` es `false`.

**BI:** descarga del reporte de calidad del maestro.

## Despliegue

1. Vincular la organización de Claude Console al plan Team y crear la llave (dueño del plan).
2. Abrir la salida HTTPS del servidor hacia `api.anthropic.com`.
3. Entrega 1: migraciones; `ANTHROPIC_API_KEY` y `PRODUCT_NAMES_AI_ENABLED=true` en `api.env`;
   reiniciar; importar el CSV de grupos; correr a mano `commercial-sync-products` y luego
   `product-names` (carga completa por Batch API).
4. BI y Abastecimiento empiezan a revisar las 2.000 más vendidas.
5. Entregas 2 a 4: migraciones; `product-search-index` a mano la primera vez.
6. Con la evaluación aprobada, `PRODUCT_MATCHING_ENABLED=true` y reiniciar.
7. Revisar `GET /product-matching/usage` la primera semana.

## Verificación

- Por entrega: pruebas unitarias y de integración del módulo, lint y las pruebas completas del repo
  antes de cada PR, con los resultados en la descripción.
- Entrega 1: la sincronización trae las columnas nuevas; la tarea `product-names` propone la
  muestra de 200; un nombre aprobado sobrevive a una sincronización y a un cambio simulado en SIESA
  (queda `desactualizado`); la exportación abre en Excel.
- Del conjunto: la corrida de punta a punta de la entrega 4 y los porcentajes de la entrega 5.
