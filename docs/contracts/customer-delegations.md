# Contrato: delegación de clientes (clasificación de usuarios, supernumerarios, reemplazos y call center)

- Slug: `customer-delegations`. Rama en los dos repos: `feat/customer-delegations`, desde `origin/master`.
- Clave del módulo: `delegacion-clientes`. Prefijo del API: `/api/v1/customer-delegations`.
- Base: los análisis de la API y de la UI del 2026-12-21 y las seis decisiones del dueño de ese mismo día.
- Estado: aprobado por el dueño el 2026-12-21.

## 1. Qué resuelve y qué queda fuera

**Resuelve.** Hoy un vendedor solo ve sus clientes en el cotizador y en actualización de listas, y la única forma de cubrirlo es mover su código en TI › Vendedores, con lo que el titular pierde su cartera. Con este módulo:

- a una persona se le asigna una **clasificación** (Supernumerario, Asesora de call center, Reemplazo, u otra que se cree);
- la clasificación define el **nivel**: `all` (todos los clientes) o `assigned` (los clientes de los vendedores que se le asignen);
- a una persona clasificada se le asignan **vendedores con fecha de inicio y de fin**;
- el titular conserva su cartera y ve y edita lo que el reemplazo hizo para sus clientes.

**Decisiones del dueño (2026-12-21).**

1. La delegación abre el cotizador, la actualización de listas y la lectura de los apoyos. **No** abre el presupuesto comercial.
2. El nivel `all` vale **solo en el cotizador**. En actualización de listas valen solo los vendedores asignados, nunca las listas generales.
3. El vendedor titular **ve y edita** lo que el reemplazo hizo para sus clientes, y su coordinador también lo edita.
4. Al terminar la delegación, lo que el reemplazo tenía en curso queda en **solo lectura para él y pasa al titular**. Lo que espera validación sigue su curso en BI.
5. Administran el módulo el líder y el responsable de BI y de Comercial, y los directores de Comercial.
6. Las clasificaciones son **editables**, con tres de arranque.

**Queda fuera** (no lo implementes):

- el presupuesto comercial y cualquier otro módulo que use el alcance comercial;
- cambiar lo que hoy ven los miembros de las áreas `bi` y `call-center` por la regla de área;
- delegar el equipo completo de un coordinador en un paso;
- avisos por persona al titular o al coordinador;
- cambiar a nombre de quién sale la oferta: sigue saliendo del vendedor del cliente;
- cerrar `GET /clientes` y `GET /commercial/customers`: es un pedido aparte;
- mostrar las delegaciones en TI › Vendedores.

## 2. Modelo de datos y migración

Migración `0136_customer_delegations`, sobre la `0135` del validador de pedidos (#234; el PR #235 cambia su id a `0135_order_expired_activity`, y el `down_revision` sigue al que esté en `master` al mergear). Se aprobó como `0135`; se renumeró porque el #234 tomó ese número antes. Revisa `alembic heads` y los PR abiertos justo antes de mergear: debe quedar una sola cabeza.

### `user_classifications` (catálogo editable)

| Columna | Tipo | Nota |
|---|---|---|
| `id` | uuid PK | |
| `key` | varchar(50), único | kebab-case, se genera del nombre |
| `name` | varchar(100), único | |
| `description` | varchar(300), null | |
| `access_level` | varchar(10) | `all` o `assigned` |
| `is_active` | bool | se desactiva, no se borra |
| `created_by_id`, `created_at`, `updated_by_id`, `updated_at` | | |

Semillas: «Supernumerario» (`assigned`), «Reemplazo» (`assigned`) y «Asesora de call center» (`all`).

### `classified_users` (una clasificación vigente por persona)

| Columna | Tipo | Nota |
|---|---|---|
| `id` | uuid PK | |
| `user_id` | uuid FK `users`, `ON DELETE CASCADE` | índice único parcial `WHERE ended_at IS NULL` |
| `classification_id` | uuid FK | |
| `valid_from` | date | |
| `valid_until` | date, null | null es sin fecha de fin |
| `note` | varchar(300), null | |
| `created_by_id`, `created_at`, `ended_at`, `ended_by_id` | | quitar la clasificación la cierra, no la borra |

### `seller_delegations` (vendedores asignados a una persona)

| Columna | Tipo | Nota |
|---|---|---|
| `id` | uuid PK | |
| `user_id` | uuid FK `users` | el delegado |
| `seller_code` | varchar(20) | validado contra el roster de vendedores activos |
| `valid_from` | date | |
| `valid_until` | date | **obligatoria**, inclusiva, hora de Bogotá |
| `reason` | varchar(300), null | |
| `created_by_id`, `created_at`, `ended_at`, `ended_by_id` | | terminar antes pone `ended_at` |

Índices en `user_id` y en `seller_code`.

### Columna nueva en `quotations`

`delegated_seller_codes text[] null`: los códigos delegados que el reemplazo usó en esa cotización o actualización (la intersección entre sus códigos delegados y los vendedores de las sucursales del contexto).

### Reglas

- **Vigencia.** Se evalúa en cada petición: `valid_from <= hoy <= valid_until` y `ended_at IS NULL`. No hay tarea programada: el acceso se cae al día siguiente de `valid_until`.
- **Datos existentes.** No hay nada que llenar.
- **Downgrade.** Borra la columna y las tres tablas.
- **Bitácora.** Cada acción se guarda en `permission_events` con antes y después: `classification_created`, `classification_updated`, `user_classified`, `user_classification_ended`, `seller_delegated`, `seller_delegation_changed`, `seller_delegation_ended`.
- **Llaves de `DelegationEvent.detail`.** Arriba va el estado después del cambio (o antes, cuando termina), y además `before` y `after` con las mismas llaves:
  - delegaciones: `seller_code`, `seller_name`, `valid_from`, `valid_until`, `reason` (y `delegation_id`);
  - personas clasificadas: `classification_name`, `access_level`, `valid_from`, `valid_until`, `note` (al quitarla, también `ended_delegations`);
  - clasificaciones: `classification_name`, `description`, `access_level`, `is_active` (y `classification_id`).

## 3. Cómo entra la delegación en el sello

El sello vive en `SalesScopeService.scope_for(principal)` y lo consumen el cotizador (con listas), los apoyos y el presupuesto comercial.

1. `SalesScope` gana `delegated_codes: tuple[str, ...] = ()`.
2. Un envoltorio, `DelegatedSalesScope`, llama a `scope_for` y después:
   - con una vista comercial activa, no agrega nada;
   - si el alcance ya es `all`, no agrega nada;
   - con delegaciones vigentes, suma sus códigos a `codes` y los deja en `delegated_codes`; si la persona era `none`, pasa a `mine`;
   - con una clasificación `all` vigente, el alcance es `all` **solo para `kind=cotizacion`**. Para `kind=lista` la clasificación `all` no cuenta: valen su cartera propia y los vendedores asignados, y sigue aplicando la regla que impide las listas generales.
3. El envoltorio se inyecta **solo** en el servicio del cotizador y en el de apoyos. El servicio del presupuesto comercial sigue con `SalesScopeService` sin envoltorio.
4. En el cotizador, los poderes de coordinador (`_coordinates`, `_team_made`, el `visible_to` del listado) usan `codes − delegated_codes`: un código delegado nunca da poderes de equipo.
5. El alcance se calcula una vez por petición.

## 4. Reglas de las cotizaciones y actualizaciones hechas por delegación

Aplican a `kind=cotizacion` y a `kind=lista`.

| Persona | Qué puede hacer |
|---|---|
| El reemplazo, con la delegación vigente | Crear, ver y editar, como con sus propios clientes |
| El reemplazo, cuando ninguno de los `delegated_seller_codes` sigue delegado a él | Solo lectura: `can_edit` es `false` y las acciones de cambio responden 403 «La delegación terminó: la cotización pasó a {titular}» |
| El vendedor titular (alguno de sus códigos está en `delegated_seller_codes`) | La ve y la edita |
| El coordinador del titular | La ve y la edita, como lo que crean sus vendedores |
| BI | Valida igual que hoy |

La oferta al cliente sigue saliendo a nombre del vendedor del cliente.

## 5. Endpoints del módulo

`require_permission("delegacion-clientes")` en todos, salvo `GET /permissions` y `GET /me`.

| Método y ruta | Quién | Request → Response |
|---|---|---|
| `GET /permissions` | autenticado | → `{can_read: bool, can_manage: bool}` |
| `GET /me` | autenticado | → `MyDelegation` |
| `GET /classifications?include_inactive=bool` | read | → `Classification[]` |
| `POST /classifications` | manage | `{name, description?, access_level}` → `Classification`. 409 si el nombre ya existe |
| `PATCH /classifications/{id}` | manage | `{name?, description?, is_active?}` → `Classification` con su `user_count`. El `access_level` no se cambia: 409 si se intenta |
| `GET /users?classification_id=&q=&status=vigente\|vencido\|todos&page=&size=` | read | → `Page[ClassifiedUser]` |
| `POST /users` | manage | `{email, classification_id, valid_from, valid_until?, note?}` → `ClassifiedUser` (201). Clasifica a una persona elegida por su correo corporativo |
| `PUT /users/{user_id}` | manage | `{classification_id, valid_from, valid_until?, note?}` → `ClassifiedUser`. Solo cambia la clasificación vigente de una persona ya clasificada |
| `DELETE /users/{user_id}` | manage | → 204. Cierra la clasificación y termina todas sus delegaciones vigentes |
| `GET /users/{user_id}/delegations?include_ended=bool` | read | → `SellerDelegation[]` |
| `POST /users/{user_id}/delegations` | manage | `{seller_codes: string[] (1..50), valid_from, valid_until, reason?}` → `SellerDelegation[]` |
| `PATCH /delegations/{id}` | manage | `{valid_until?, reason?}` → `SellerDelegation` |
| `DELETE /delegations/{id}` | manage | → 204. La termina hoy |
| `GET /sellers?q=&page=&size=` | read | → `Page[SellerOption]` |
| `GET /history?user_id=&page=&size=` | read | → `Page[DelegationEvent]` |

### Errores, con `detail` en español

- `POST /users`: 404 si el correo no tiene usuario; 409 si la persona ya tiene una clasificación vigente (esa se edita con el `PUT`); y los mismos 409 y 422 del `PUT`.
- `PUT /users/{user_id}`: 404 si el usuario no existe o no tiene una clasificación vigente; 409 si está inactivo; 422 si la clasificación es `all` y la persona ya ve todo por su rol o su área, o si es coordinador con equipo; 422 si `valid_until < valid_from`.
- `POST /users/{user_id}/delegations`: 422 si la persona no tiene una clasificación vigente o si `valid_until < valid_from`; 404 si un código no es un vendedor activo; 409 si ya tiene ese vendedor en fechas que se cruzan o si el código es suyo.
- Las delegaciones de vendedores se permiten con cualquier clasificación vigente: con `all` sirven para actualización de listas.

### Cambios en endpoints que ya existen (solo agregan)

- `GET /quotations/permissions`: agrega `delegated_sellers: DelegatedSeller[]`. `sales_scope` conserva sus cuatro valores.
- `GET /quotations/customers` y `GET /quotations/business-groups`: aceptan `scope=delegated`, que devuelve solo los clientes de los vendedores delegados.
- `GET /quotations` (resumen): agrega `salesperson_code` y `salesperson_name` del cliente.
- Cotización completa: agrega `delegated_from: {code, name}[] | null` y `read_only_reason: string | null`, que trae «La delegación terminó: la cotización pasó a {titular}» (o «la actualización pasó a…») cuando es de solo lectura para quien la pide porque su delegación terminó, y `null` en cualquier otro caso.
- `GET /quotations/customers` trae `salesperson_code` y `salesperson_name` de cada cliente en todas las combinaciones, también `scope=all&kind=lista` (el selector «Por cliente»).
- `GET /salespeople/me`: agrega `delegated_codes`.
- Actualización de listas: `/price-lists?kind=lista`, el 403 de lista general y el 422 `elige_lista` cuentan las sucursales de los vendedores delegados igual que las propias.
- El 403 «fuera de tu cartera» dice que la delegación terminó, y cuándo, si ese es el motivo.

## 6. Tipos TypeScript

```ts
export type AccessLevel = "all" | "assigned";

export type Classification = {
  id: string;
  key: string;
  name: string;
  description: string | null;
  access_level: AccessLevel;
  is_active: boolean;
  user_count: number;
};

export type DelegationStatus = "vigente" | "programada" | "vencida" | "terminada";

export type SellerDelegation = {
  id: string;
  seller_code: string;
  seller_name: string;
  seller_team: string | null;
  valid_from: string; // AAAA-MM-DD
  valid_until: string; // AAAA-MM-DD
  reason: string | null;
  status: DelegationStatus;
  created_by_name: string;
  created_at: string;
  ended_by_name: string | null;
  ended_at: string | null;
};

export type ClassifiedUser = {
  id: string;
  user: { id: string; name: string; email: string; is_active: boolean };
  classification: Classification;
  valid_from: string;
  valid_until: string | null;
  status: "vigente" | "vencido";
  note: string | null;
  active_sellers: SellerDelegation[];
  has_quoter_access: boolean;
  warnings: "sin_cotizador"[];
  created_by_name: string;
  created_at: string;
};

export type DelegatedSeller = { code: string; name: string; valid_until: string };

export type MyDelegation = {
  classification: { key: string; name: string; access_level: AccessLevel } | null;
  valid_until: string | null;
  sellers: (DelegatedSeller & { valid_from: string })[];
};

export type SellerOption = {
  code: string;
  name: string;
  team: string | null;
  coordinator_name: string | null;
  delegates: { user_name: string; valid_until: string }[];
};

export type DelegationEvent = {
  at: string;
  by_name: string;
  action: string;
  user_name: string;
  detail: Record<string, unknown>;
};

export type Page<T> = { items: T[]; total: number; page: number; size: number };

// Cotización completa (agregados)
export type QuotationDelegationFields = {
  delegated_from: { code: string; name: string }[] | null;
  read_only_reason: string | null;
};
```

## 7. Permisos

- Catálogo: `Module("delegacion-clientes", "Delegación de clientes", ("bi", "comercial"), …)`, sin `locked`. Sigue la skill `modulo-con-permisos` completa.
- `read`: clasificaciones, personas clasificadas, sus delegaciones, el buscador de vendedores y la bitácora.
- `manage`: crear y editar clasificaciones, clasificar y desclasificar personas, y asignar, extender y terminar delegaciones.
- Quién tiene `manage` sin configurar nada: el líder y el responsable de BI y de Comercial, los administradores, y quien tenga `comercial-director` por nombre. Los coordinadores y los asesores no.
- **Clasificar a alguien no le da el cotizador.** La persona necesita `cotizador` o `actualizacion-listas` por su rol de área. `ClassifiedUser.has_quoter_access` y `warnings` lo avisan.

## 8. Criterios de aceptación de la UI

### Módulo «Delegación de clientes» (`/{área}/delegacion-clientes`, categoría «Gestión comercial», áreas BI y Comercial)

1. **Entrada.** `requireModule(area, "delegacion-clientes")`; sin la clave no se llega. Los permisos se leen de `GET /customer-delegations/permissions`, no se deducen del área.
2. **Pestaña «Personas».** Tabla con una fila por persona clasificada: Persona (nombre y correo; badge «Inactiva» si aplica), Clasificación, Clientes que ve («Todos los clientes en el cotizador», «Clientes de N vendedores» con la lista al enfocar, o el nombre si es uno), Vigencia, Estado y Acciones. Buscador por persona o vendedor, filtro de estado («Vigentes» por defecto) y filtro de clasificación. Los cuatro estados de datos (carga, error, vacío, vacío por filtros).
3. **Clasificar a una persona.** Diálogo con: persona por correo corporativo con sugerencias, clasificación, «Desde» (hoy por defecto), «Hasta» opcional y nota. Muestra el nivel que da la clasificación. Si la persona no tiene el cotizador, avisa sin bloquear.
4. **Asignar vendedores.** Desde la fila de la persona: buscador de vendedores por código o nombre (muestra equipo y quién más lo tiene delegado), selección múltiple, «Desde» y «Hasta» obligatorias y motivo. Antes de guardar, una frase que resume lo que va a pasar.
5. **Detalle de la persona.** Sus delegaciones con estado (vigente, programada, vencida, terminada), extender o acortar la fecha, terminar una, y la bitácora de cambios.
6. **Terminar.** Confirmación corta que dice qué deja de ver la persona y que lo que tenía en curso pasa al titular. Quitar la clasificación termina todas sus delegaciones.
7. **Pestaña «Clasificaciones».** Lista con nombre, nivel, personas vigentes y estado. Con `manage`: crear, renombrar y desactivar. El nivel no se cambia después de creada.
8. **Sin `manage`.** Todo se ve, nada se edita: no aparecen los botones de cambio.
9. **Errores.** El `detail` del API se muestra tal cual.

### Cotizador y actualización de listas

10. **«Nueva cotización» y «Asignar cliente».** Con vendedores delegados aparece el chip «Clientes delegados» (`scope=delegated`), con un texto que dice de quién son y hasta cuándo. Con clasificación `all` aparece el chip existente «Todos los clientes».
11. **Cotización abierta.** Junto a «Creada por», la línea «Por delegación: cliente de {vendedor} ({código})» cuando `delegated_from` trae datos. La ven el reemplazo, el titular y BI.
12. **Listado.** Columna «Vendedor del cliente» cuando se ven cotizaciones de otros o la persona tiene delegaciones.
13. **Delegación terminada.** La cotización se abre en solo lectura para el reemplazo, con el mensaje del API.
14. **Actualización de listas · Por cliente.** Cada opción del selector muestra el vendedor del cliente.

### General

15. Textos en español, DESIGN.md respetado, tema claro y oscuro, 1440 y 390 px, y todo operable con teclado.
16. `docs/workspace-access.md` actualizado.

## 9. Pruebas que no pueden faltar (API)

- El presupuesto comercial **no** recibe la delegación: un reemplazo no ve ni diligencia el presupuesto del titular.
- Un coordinador con un vendedor delegado de otro equipo **no** gana poderes de equipo sobre ese vendedor.
- La clasificación `all` da todos los clientes en `kind=cotizacion` y **no** en `kind=lista`.
- El acceso se cae al día siguiente de `valid_until` y al terminar la delegación.
- Con la delegación terminada, el reemplazo queda en solo lectura y el titular y su coordinador editan.
- Permisos con `REAL_PERMISSION_GATES = True`: sin la clave no se entra; con `read` no se cambia nada.

## 10. Orden de despliegue

1. API, con la migración `0136`.
2. UI, que depende del PR de la API y se mergea después.
3. Después del despliegue: confirmar quién tiene `manage` en BI y en Comercial, y avisar a TI que los reemplazos ya no se hacen moviendo el código en TI › Vendedores.

## 11. Commits

Commits independientes, un PR por repo.

- API: contrato; migración y modelos; módulo (dominio, servicio, router, permisos); envoltorio del sello; reglas del cotizador y listas; documentación.
- UI: módulo (personas); clasificaciones; cotizador y listas; documentación.

## 12. Riesgos conocidos

- **Fugas.** El riesgo mayor es que la delegación llegue al presupuesto comercial o dé poderes de equipo. Lo cubren el envoltorio, el ajuste de coordinador y las pruebas de la sección 9.
- **Nivel `all` en el cotizador.** Quien lo tenga ve también las cuentas internas y los grupos empresariales, igual que hoy los miembros del área `call-center`.
- **Caché de permisos en la UI.** Dura 5 minutos: el chip puede seguir un rato después de terminar la delegación. El API responde 403 desde el primer momento.
- **Lecturas abiertas que ya existen.** `GET /clientes` y `GET /commercial/customers` no pasan por el sello. No cambian con este contrato.
