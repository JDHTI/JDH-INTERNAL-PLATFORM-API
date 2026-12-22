# Delegación de clientes

Supernumerarios, reemplazos y asesoras del call center trabajan clientes que no son suyos en el
cotizador y en la actualización de listas, sin mover el código del vendedor titular. Módulo:
`app/modules/customer_delegations`. Prefijo: `/api/v1/customer-delegations`. Clave del catálogo:
`delegacion-clientes`. Contrato: [contracts/customer-delegations.md](contracts/customer-delegations.md).

## Conceptos

- **Clasificación.** Catálogo editable (`user_classifications`). Cada una tiene un nivel que no
  cambia después de creada:
  - `all`: todos los clientes, **solo en el cotizador**;
  - `assigned`: los clientes de los vendedores que se le asignen.

  Semillas de la migración `0137`: «Supernumerario» (`assigned`), «Reemplazo» (`assigned`) y
  «Asesora de call center» (`all`). Desactivar una clasificación le quita el acceso a quienes la
  tienen y ya no se puede asignar.
- **Persona clasificada.** Una clasificación vigente por persona (`classified_users`), con
  «Desde» y «Hasta» opcional. Quitarla la cierra (`ended_at`), no la borra, y termina todas sus
  delegaciones vigentes.
- **Vendedor asignado.** `seller_delegations`: un código de `consumo.vendedores` activo, con
  «Desde» y «Hasta» obligatorias e inclusivas (hora de Bogotá). Se permite con cualquier
  clasificación vigente: con `all` sirve para la actualización de listas.
- **Vigencia.** Se evalúa en cada petición: el acceso se cae al día siguiente de `valid_until`,
  al terminar la delegación o al quitar la clasificación. No hay tarea programada. Las
  delegaciones solo cuentan mientras la clasificación de la persona esté vigente.

## Cómo entra en el alcance comercial

El alcance vive en `SalesScopeService.scope_for` (ver [salespeople.md](salespeople.md)). El
envoltorio `DelegatedSalesScope` (`application/scope.py`) lo completa:

- con una vista comercial activa, o si el alcance ya es `all`, no agrega nada;
- los vendedores asignados vigentes se suman a `codes` y quedan en `delegated_codes` (solo los que
  la persona no tenía); `none` pasa a `mine`;
- la clasificación `all` da `all` en el cotizador; su `list_scope` conserva la cartera propia más
  los vendedores asignados para la actualización de listas, que nunca abre las listas generales;
- `ended_delegations` guarda los vendedores que tuvo y ya no, con su último día: explican el 403.

**Dónde llega.** Solo al cotizador (con la actualización de listas) y a los apoyos
(`supports_sales_scope`, sin el nivel `all`). **El presupuesto comercial no recibe la
delegación**: sigue con `SalesScopeService`, así que un reemplazo no ve ni diligencia el
presupuesto del titular. Un código delegado **nunca da poderes de coordinador**: el cotizador usa
`base_codes` (propios y del equipo) para ellos.

## Cotizaciones y actualizaciones hechas por delegación

`quotations.delegated_seller_codes` guarda los vendedores delegados de las sucursales con que se
hizo (cotización o `kind=lista`). Las reglas:

| Persona | Qué puede |
| --- | --- |
| El reemplazo, con la delegación vigente | Crear, ver y editar |
| El reemplazo, cuando ningún código sigue delegado a él | Solo lectura: `can_edit` `false`; los cambios responden 403 «La delegación terminó: la cotización pasó a {titular}» |
| El titular (uno de sus códigos está en la columna) | Ver y editar; también la lista con «Mías» |
| El coordinador del titular | Ver y editar, como lo que crean sus vendedores |
| BI | Valida igual que siempre |

La oferta sigue saliendo a nombre del vendedor del cliente.

**Mensaje de cartera.** Si el motivo de un 403 «no está en tu cartera» es una delegación
terminada, dice cuál y cuándo: «La delegación de PEREZ ANA (0051) terminó el 20/12/2026: el
cliente 900315138 ya no está en tu cartera».

## Endpoints

`require_permission("comercial-director", "delegacion-clientes")` en todos, salvo
`GET /permissions` y `GET /me`.

| Método y ruta | Quién | Uso |
| --- | --- | --- |
| `GET /permissions` | autenticado | `{can_read, can_manage}` |
| `GET /me` | autenticado | Clasificación vigente y vendedores asignados (vigentes o programados) |
| `GET /classifications?include_inactive=` | read | Catálogo con `user_count` (personas vigentes) |
| `POST /classifications` | manage | `{name, description?, access_level}`; 409 si el nombre existe |
| `PATCH /classifications/{id}` | manage | `{name?, description?, is_active?}`; 409 si cambia `access_level` |
| `GET /users?classification_id=&q=&status=vigente\|vencido\|todos&page=&size=` | read | Personas clasificadas; `q` busca por persona o vendedor |
| `POST /users` | manage | `{email, classification_id, valid_from, valid_until?, note?}`: clasifica por correo. 404 sin usuario; 409 si ya tiene una vigente, si está inactiva o la clasificación está desactivada; 422 por fechas o por nivel |
| `PUT /users/{user_id}` | manage | Cambia una clasificación vigente; 404 si no tiene una |
| `DELETE /users/{user_id}` | manage | Cierra la clasificación y termina sus delegaciones |
| `GET /users/{user_id}/delegations?include_ended=` | read | Vigentes y programadas, o todas |
| `POST /users/{user_id}/delegations` | manage | `{seller_codes (1..50), valid_from, valid_until, reason?}` |
| `PATCH /delegations/{id}` | manage | `{valid_until?, reason?}` |
| `DELETE /delegations/{id}` | manage | La termina hoy |
| `GET /sellers?q=&page=&size=` | read | Vendedores activos con equipo, coordinador y quién los tiene |
| `GET /history?user_id=&page=&size=` | read | Bitácora del módulo |

**Errores de las delegaciones:** 422 sin clasificación vigente, con `valid_until < valid_from` o
con la fecha final ya pasada; 404 si un código no es un vendedor activo; 409 si la persona ya
tiene ese vendedor en fechas que se cruzan o si el código es suyo.

**Nivel `all`:** 422 si la persona ya ve todos los clientes por su rol o su área (BI, call
center, líder de Comercial, directores, administradores) o si es coordinador con equipo.

**Cambios en otros endpoints:** `GET /quotations/permissions` trae `delegated_sellers`;
`/quotations/customers` y `/quotations/business-groups` aceptan `scope=delegated`; el resumen
de `GET /quotations` trae `salesperson_code` y `salesperson_name`; la cotización completa trae
`delegated_from` y `read_only_reason` (el texto «La delegación terminó…» cuando quien la pide
solo la lee por eso; `null` en otro caso); `GET /salespeople/me` trae `delegated_codes`.

**Bitácora para la UI:** cada `detail` trae arriba el estado después del cambio (o antes, al
terminar) y además `before` y `after`. Delegaciones: `seller_code`, `seller_name`, `valid_from`,
`valid_until`, `reason`. Personas: `classification_name`, `access_level`, `valid_from`,
`valid_until`, `note`. Clasificaciones: `classification_name`, `description`, `access_level`,
`is_active`.

## Permisos

- `read`: clasificaciones, personas, delegaciones, buscador de vendedores y bitácora.
- `manage`: todo lo que los cambia.
- Lo tienen sin configurar nada: los administradores, el líder y el responsable de un área donde
  el módulo esté encendido (BI y Comercial por defecto), y quien tenga `comercial-director` por
  nombre en Comercial. Un rol con `*` en BI o en Comercial también lo recibe, como cualquier
  módulo encendido por defecto.
- **Clasificar no da el cotizador.** La persona necesita `cotizador` o `actualizacion-listas`
  por su rol de área: `has_quoter_access` y `warnings: ["sin_cotizador"]` lo avisan.

**Bitácora** (`permission_events`): `classification_created`, `classification_updated`,
`user_classified`, `user_classification_ended`, `seller_delegated`,
`seller_delegation_changed` y `seller_delegation_ended`, con antes y después.

## Despliegue

Migración `0137_customer_delegations` (sobre la `0136` de Seguimiento de ventas, #237): tres tablas, sus
semillas y la columna de cotizaciones. No llena datos. Después: confirmar quién tiene `manage` en
BI y en Comercial, y avisar a TI que los reemplazos ya no se hacen moviendo el código en
TI › Vendedores.
