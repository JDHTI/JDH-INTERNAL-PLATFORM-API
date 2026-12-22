# Seguimiento de ventas

La venta del mes de Presupuesto comercial con su detalle: por cliente, vendedor, proveedor y producto,
en los niveles que cada persona elige (2026-12-21). Las reglas de negocio están en
[`reglas/seguimiento-ventas.md`](reglas/seguimiento-ventas.md) y el diseño en
[`superpowers/specs/2026-12-21-seguimiento-ventas-design.md`](superpowers/specs/2026-12-21-seguimiento-ventas-design.md).

- **Módulo:** `app/modules/commercial_budget` (es su extensión): `domain/tracking.py`,
  `application/tracking.py`, `infrastructure/tracking_source.py`, `presentation/tracking_router.py`.
- **Prefijo:** `/api/v1/sales-tracking`.
- **Migración:** `0136_sales_tracking`.
- **Permiso:** `seguimiento-ventas`, BI y Comercial, solo lectura, con `member_read`: todo miembro con
  rol entra. No pide `presupuesto-comercial`. El alcance lo da `salespeople`.

## Datos

- **`sales_month_lines`**: una fila por mes, sucursal de cliente, referencia y C.O., con venta, costo,
  cantidad y líneas. Son unas 108.000 filas al mes. Las copia la tarea `commercial-budget-sales` en la
  misma lectura del DWH de la que sale `sales_month_customers`: por eso el detalle y el tablero
  cuadran.
- **`sales_month_loads.detail_lines`**: filas del detalle de cada mes. `NULL` es un mes copiado antes de
  este módulo; las corridas siguientes lo copian completo una vez, hasta
  `COMMERCIAL_BUDGET_BACKFILL_MONTHS` por corrida, también si está cerrado (su tablero es la foto del
  cierre). Un mes cerrado que ya tiene detalle no cambia.
- **Lectura parcial:** si el DWH trae menos de la mitad de lo ya copiado, el mes conserva su copia y la
  corrida lo reporta en `revisar`.
- **Cierre y copia a la vez:** los dos toman el mismo candado por mes. Si las ventas se copiaron después de
  armar la foto, el cierre responde 409 y se intenta de nuevo.
- **`sales_tracking_assignments`**: quién tenía cada cliente al cerrar un mes, para todos los clientes
  de sus 5 meses. Se escribe en la transacción del cierre y se borra al reabrir.

Los nombres y los demás campos salen de `customers`, `products`, `commercial_suppliers` y
`sales_centers` al consultar.

## Cómo consulta

1. Las filas del tablero del presupuesto dan los vendedores: el alcance, los ocultos y, en un mes
   cerrado, sus equipos. Los filtros de vendedor, equipo y regional se resuelven ahí.
2. Las ventas se unen a esos vendedores en SQL. Un vendedor fuera del alcance nunca entra a la consulta.
3. Un nivel son dos sentencias sobre la misma foto de la base (`REPEATABLE READ`): las sumas de todos
   los valores, ordenadas y cortadas a la página, y los conteos solo de esa página. En la primera
   página las mismas dos traen el total, y usan una sola conexión.

Medido el 2026-12-21 en un equipo de desarrollo, con 5 meses de 112.000 filas sintéticas, 74.000 clientes y
28.000 productos: de 1 a 2 s con todos los vendedores y menos de 1 s con uno. Con el equipo sin memoria
libre llegó a 5 s. Falta medirlo en el servidor.

## API (`/api/v1/sales-tracking`)

| Método y ruta | Uso |
| --- | --- |
| `GET /permissions` | `can_read` y `scope` (`all`, `team`, `mine`, `none`). Abierto; lo demás responde 403 sin el permiso |
| `GET /fields` | los campos: `key`, `label` y `group` (Venta, Cliente, Vendedor, Proveedor, Producto) |
| `GET /periods` | los meses del presupuesto, el más reciente primero, con su estado |
| `GET /{period}/summary` | `salesperson`, `team` y `regional`, repetibles. Los totales contra el presupuesto (`totals`, la misma forma del tablero), las opciones del alcance, `sales_loaded_at`, `missing_months` y `comparisons_today` |
| `POST /{period}/query` | `levels` (0 a 3 campos en orden), `path` (los valores abiertos encima), `filters` (`[{field, values}]`; `""` es «(sin dato)»), `sort`, `descending`, `limit` (≤ 200) y `offset`. Devuelve `level`, `items` (`value`, `label` y las medidas), `has_more`, `total` (solo en la primera página del primer nivel), `missing_months` y `comparisons_today` |
| `POST /{period}/options` | `field`, `q`, `filters` y `limit` (≤ 200). Los valores de un campo con venta en los cortes, los que más vendieron primero, bajo los demás filtros |

- **Medidas:** `net`, `last_year_net`, `variation`, `margin`, `last_year_margin`, `average_net`,
  `average_months`, `quantity`, `last_year_quantity`, `references`, `last_year_references`, `customers`,
  `last_year_customers`, `suppliers` y `last_year_suppliers`. Las fracciones van como fracción (0,18 = 18 %).
- **Orden (`sort`):** `net`, `last_year_net`, `variation`, `margin`, `last_year_margin`, `average_net`,
  `quantity`, `references`, `customers`, `suppliers` y `label`. Lo que no tiene cifra va al final.
- **Promedio día:** lo calcula la pantalla (`net` ÷ días hábiles transcurridos), con el mismo ritmo del
  presupuesto.
- **422:** más de 3 niveles, un campo repetido o desconocido, o una ruta tan larga como los niveles.

## Primera corrida después de desplegar

La tarea copia el detalle de la historia (unos 24 meses, de 2 a 6 s cada uno). Mientras tanto la vista lista
los meses que faltan, y **no se puede cerrar un mes del presupuesto** hasta que estén los 5 de sus cortes.
«Sincronizar» en Presupuesto comercial la lanza de inmediato.
