# Vendedores y alcance comercial

Vincula a cada usuario de la plataforma con su código de vendedor o de coordinador, y de ahí
decide qué clientes puede cotizar. El servidor aplica el alcance; el cliente no lo elige. Módulo:
`app/modules/salespeople`.

## Fuente

`consumo.vendedores` del DWH:

- `codigo`: el vendedor.
- `correo`: su correo corporativo. Solo lo tiene una minoría (111 de 587 activos, noviembre 2026).
- `equipo`: el nombre de su equipo (`consumo.equipos.nombre`).

`consumo.supervisores` del DWH es el maestro comercial de coordinadores y directores (24 filas,
noviembre 2026). Se lleva a mano y es el que manda (2026-11-24): **nada del equipo se toma de
SIESA** (`cod_supervisor` y `supervisor` de `vendedores` no se usan).

- **`nit`:** el código del coordinador en la plataforma.
- **`correo`:** su correo corporativo. Lo tienen 23 de 24, en mayúsculas.
- **`rol`:** `Coordinador`, `Director` o `Coordinador y Director`.
  - Coordinan equipo `Coordinador` y `Coordinador y Director`.
  - `Director` solo no tiene equipo; su visibilidad sale del permiso `comercial-director`.
- **`equipo_key`:** su equipo en `consumo.equipos` (31 equipos de nombre único).

**Equipo de un coordinador:**

- **Cadena:** correo → `supervisores.equipo_key` → `equipos.nombre` → `vendedores.equipo`, solo
  los vendedores activos.
- **Por qué por nombre:** `vendedores` no publica `equipo_key`. Si se renombra un equipo en el
  maestro, el cruce se rompe hasta que la vista publique la llave.
- **Cobertura (noviembre 2026):** 116 de 587 vendedores activos están en un equipo con
  coordinador, que es el 96,6 % de la venta de 90 días. 13 están en equipos sin coordinador.

## Vínculos (`salesperson_links`)

Una fila por `(kind, code)`, con `kind` `seller` o `supervisor`. Un código es de una persona como
máximo; una persona puede tener varios.

| `source` | Qué es |
| --- | --- |
| `auto` | Por correo: `POST /salespeople/sync` guarda un vínculo por cada vendedor activo, y por cada coordinador con equipo de `supervisores`, cuyo correo es de un usuario activo |
| `manual` | Lo hizo un administrador en el panel. Gana sobre el correo |
| `excluded` | Un administrador lo desvinculó. Sin usuario: el correo no lo vuelve a vincular solo |

Mientras una persona no tenga vínculos de vendedor guardados, su correo la vincula en vivo, salvo
a códigos que ya tiene otra persona o que fueron desvinculados. Con los coordinadores pasa lo
mismo desde el 2026-11-24: su correo en `supervisores` le da su código, y con él su equipo, sin
que un administrador lo vincule. El `kind` sigue llamándose `supervisor`.

**Caso que lo motivó:** Juan Rojas, coordinador del equipo SENIOR MEDELLIN, con 8 vendedores
activos en el maestro. La plataforma solo vinculaba supervisores a mano y con el catálogo de SIESA,
así que no veía ni su equipo ni sus clientes.

## Alcance

| Alcance | Quién | Qué cotiza |
| --- | --- | --- |
| `all` | Admin, owner, moderador; todo miembro o responsable de BI; líder o responsable de Comercial | Todos los clientes |
| `team` | Coordinador del maestro comercial (por correo o vinculado a mano) | Clientes de los vendedores activos de su equipo, más sus propios códigos |
| `mine` | Vinculado a uno o más códigos de vendedor | Clientes de sus códigos |
| `none` | Cualquier otro, también miembros de Comercial sin vínculo | Nada hasta que TI lo vincule |

BI y Comercial salen de `QUOTATIONS_APPROVER_AREA_SLUG` y `QUOTATIONS_MANAGER_AREA_SLUG`.

## Dónde se aplica (cotizador)

- `GET /quotations/customers`: con alcance `team`, `mine` o `none` se ignora `scope` y se
  devuelve la cartera. Con `all` la persona sigue eligiendo `mine` o `all`.
- `POST /quotations`: 403 si ninguna sucursal del NIT es de sus códigos.

### Segmentación por sucursal y vendedor (2026-12-04, Daniel)

La unidad de visibilidad es la pareja **sucursal–vendedor** (`cod_vendedor` de cada sucursal de
`consumo.clientes`). Un vendedor ve un cliente porque tiene al menos una sucursal suya, y dentro
del cliente solo ve sus sucursales. La lista de precios nunca decide qué clientes ve.

- **Vendedor (`mine`) y coordinador (`team`):** solo las sucursales de sus códigos (o de los de su
  equipo).
  - Cotizar el NIT completo usa solo esas sucursales: la lista, el canal, el C.O. y el vendedor
    salen de ellas, y también las ventas de la ventana y los apoyos NIT-sucursal.
  - Una sucursal de otro vendedor responde 403, aunque el NIT tenga una suya. Antes se podía
    elegir cualquier sucursal.
  - El selector de sucursales (`/customer-branches`) muestra solo las suyas.
  - Los grupos empresariales se cotizan solo con sus sucursales del grupo; antes entraban
    todos los NIT y sus ventas.
  - La cotización guarda la cartera del creador (`quotations.seller_scope`, migración 0110).
    Al refrescarla se usa esa cartera, la refresque quien la refresque.
- **Cuentas internas** (`SALES_INTERNAL_ACCOUNTS`, temporal hasta que el DWH las marque):
  0001, 0010, 0048, 0257 SERVICIOS JDH, 0314 JDH MARKET, 1112, 1111 ACO URABA, 0077 y 200 CALL
  CENTER, 9999 y 2222 CLIENTE OCASIONAL, 0197 HOGARES JDH.
  - Ningún vendedor ni coordinador ve sus sucursales, ni en el buscador ni al cotizar.
  - Para BI, los directores y los administradores no votan en el contexto mientras exista una
    sucursal comercial. Si el cliente solo tiene cuentas internas, deciden ellas.
  - El buscador muestra el vendedor comercial con más sucursales, nunca una cuenta interna
    mientras exista uno comercial. Antes salía `max()` del código y del nombre por separado.
- **Sin mayoría entre listas o canales:** al crear una cotización por NIT, si las sucursales que
  cuentan tienen distinta lista de precios o canal, responde 422 con `code: elige_sucursal` y
  `branches`, y se elige la sucursal. Varios C.O. con la misma lista siguen con su regla
  (Nacional o el C.O. más caro). Un borrador anterior que se refresca sigue fusionando.
- **Desempate:** ya no gana el código menor (0257 ganaba todos los empates); gana la primera
  sucursal por id.
- **Apoyos:** ver [apoyos-proveedores.md](apoyos-proveedores.md). **Actualización de listas:**
  ver [actualizacion-listas.md](actualizacion-listas.md).
- Qué cotizaciones ve cada uno ya no depende del alcance: ver `docs/cotizador.md` (quien no
  valida ve solo las que creó).
- `GET /quotations/permissions` trae `sales_scope`.

Las solicitudes de apoyo no se tocan: no tienen cliente ni vendedor, siguen por quien las pide.

### Delegación de clientes (2026-12-21)

Un reemplazo ya no se hace moviendo el código del titular aquí: se clasifica a la persona y se
le asignan vendedores con vigencia en Delegación de clientes (ver
[delegacion-clientes.md](delegacion-clientes.md)). El envoltorio `DelegatedSalesScope` completa
el alcance de esta tabla:

- suma los vendedores asignados vigentes a `codes` y los deja en `delegated_codes`; `none` pasa
  a `mine`;
- la clasificación `all` da `all` **solo en el cotizador** (`list_scope` para las listas);
- con una vista comercial activa, o si el alcance ya es `all`, no agrega nada.

Lo reciben el cotizador (con la actualización de listas) y los apoyos. **El presupuesto
comercial no**: sigue con `SalesScopeService`. `GET /salespeople/me` responde el alcance del
cotizador y trae `delegated_codes`.

## Endpoints (`/salespeople`)

| Método y ruta | Quién | Uso |
| --- | --- | --- |
| `GET /me` | autenticado | `{scope, seller_codes, supervisor_codes, codes, delegated_codes}`; `codes` `null` es todo; `delegated_codes`, los vendedores asignados hoy (2026-12-21) |
| `GET /roster?kind=seller\|supervisor&q=&linked=&active_only=&page=&size=` | admin o moderador | Vendedores o supervisores con quién tiene cada código (`holder_email`, `link`) |
| `GET /links?email=` | admin o moderador | Usuario y sus vínculos |
| `POST /links` `{email, kind, code}` | admin | Vincula a mano. 404 si el código no está en SIESA o la persona no existe; 409 si otra persona lo tiene a mano |
| `DELETE /links/{id}` | admin | Desvincula (queda `excluded`) |
| `POST /sync` | admin | Vincula por correo: `{created, matched, without_user}` |

La bitácora de permisos registra `salesperson_linked`, `salesperson_unlinked` y
`salespeople_synced`.

## Despliegue

Migración `0045_salesperson_links`. Después, `POST /salespeople/sync` una vez (o desde el panel)
para guardar los 111 vínculos por correo; sin eso el correo igual los vincula en vivo.
