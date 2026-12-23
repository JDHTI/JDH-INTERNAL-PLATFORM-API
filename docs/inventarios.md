# Inventarios

Primer módulo de la sección **«Ventas e inventarios»** (2026-12-07). Muestra el inventario de hoy de cada C.O. contra la venta a costo de una ventana de días: días de inventario, referencias agotadas con venta, sobreinventario y referencias sin venta.

No es un maestro general: es un módulo propio con su permiso. La API está en `app/modules/inventory`, bajo `/api/v1/inventory`.

## Permisos

| Clave | Áreas por defecto | `read` | `manage` |
| --- | --- | --- | --- |
| `inventarios` | BI y Abastecimiento | todo el módulo y el buscador de proveedores (`/commercial/suppliers`) | — (el módulo es de solo lectura) |

El módulo no tiene `GET /permissions`: quien lo lee lo ve completo. Un administrador concede `read` rol por rol en `/ti/administracion/permisos`.

## Reglas

Acordadas con el área el 2026-12-07.

**Segmentos de bodega.** Cada bodega cae en uno:

| Segmento | Regla |
| --- | --- |
| `bp` | grupo de SIESA «BP», bodegas principales |
| `bsp` | grupo «BSP», solicitudes puntuales |
| `promocional` | grupo PROMOCIONES |
| `otras` | el resto: importaciones en tránsito, devoluciones a proveedor, cambios de factura, satélites |

- El grupo se filtra por **código** (`BP`), nunca por descripción: SIESA tiene otros dos grupos que también se llaman «BODEGAS PRINCIPALES».
- La respuesta trae el valor de los cuatro segmentos.

**Bodegas elegidas** (2026-12-07: «una o varias bodegas» de cualquier grupo):
- Las cifras (inventario, venta, días, agotadas, sobreinventario) cuentan **los segmentos completos elegidos (`segments`) más las bodegas sueltas (`warehouses`)**. Por ejemplo, `segments=bp&warehouses=MDE25` es todo BP más la cava de Listo el Pollo.
- Sin `segments` ni `warehouses` entran todos los segmentos menos los promocionales. Con solo `warehouses` cuentan solo esas bodegas.
- **La venta es la que despacharon las bodegas elegidas**, para que inventario y venta midan las mismas bodegas. Con los valores por defecto la venta de Antioquia queda en $32.003 M: la de las promocionales y otras bodegas que se dejan fuera es menor al 1 %.
- Los códigos van como los escribe SIESA: dos traen minúscula (`VUPx`, `BTAx`).

**C.O.:** el de la bodega, tanto para el inventario como para la venta (la bodega que despachó: `ventas.cod_bodega` → `bodegas.co`). Frente al C.O. del documento solo se mueven 006 (va a Occidente) y 007 (va a JDH Market Apartadó).

**Desgloses** (`by`):

| Desglose | Cada fila es |
| --- | --- |
| `co` (por defecto) | un C.O.; una referencia se mide en su C.O. |
| `bodega` | una bodega elegida, con la venta que despachó; una referencia está agotada en esa bodega |
| `categoria`, `subcategoria`, `linea`, `fabricante`, `proveedor` | un valor del maestro de productos, por inventario de mayor a menor; las referencias sin valor van al final («Sin categoría»…) |

- Una fila sin inventario ni venta no sale.
- El total nacional es la suma de las filas. Por bodega, las agotadas suman más que por C.O.: una referencia puede faltar en la cava y estar en la principal.

**Costo del inventario:** `costo_prom_tot_ins`, el costo promedio por instalación. Es el que muestran los reportes de SIESA y el único que tiene historia de cierre de mes.

**Venta a costo:**
- Sale de `consumo.ventas.costo` de la ventana. Las devoluciones restan.
- No cuenta el artículo de descuentos comerciales.
- La ventana son los días completos antes de hoy, porque la venta de hoy sigue entrando.

**Canal:** es el canal **actual** del cliente (`consumo.clientes.canal`). Solo filtra la venta: el inventario no tiene canal. Con un canal, los días de inventario dicen cuánto dura todo el inventario al ritmo de ese canal.

**Ventana de venta:** siempre los **últimos 30 días completos** (2026-12-23). La pantalla ya no la elige.

**Días de inventario** = inventario ÷ (venta a costo ÷ 30):
- Siempre en **días calendario**, como el tablero del área (2026-12-23: se quitó la opción de días hábiles).
- Sin venta a costo no hay días.
- La respuesta conserva `working_days` (días en hábiles) por compatibilidad; la pantalla no lo muestra.

**Festivos.** Salen de la librería `holidays`, la misma de PQRSF. El 2026-12-07 se cruzó con Nager.Date y con api-colombia.com: coinciden de 2023 a 2027 (19 festivos en 2026 y 19 en 2027).
- Hábiles de 2026: ene 25, feb 24, mar 25, abr 24, may 24, jun 23, jul 25, ago 24, sep 26, oct 26, nov 23 y dic 25.
- El calendario del DWH no sirve: `dim_fecha` no tiene festivos y su hábil es de lunes a viernes. El de SIESA (t053) llega solo hasta 2026, le faltan festivos de 2023 y 2025, y marca los domingos como festivo.

**Estado de cada referencia** en un C.O., en este orden:

| Estado | Regla |
| --- | --- |
| `agotada` | venta a costo positiva en la ventana y existencia ≤ 0 en los segmentos, también sin fila de inventario. Los artículos de servicio (costo 0) no cuentan |
| `sin_venta` | inventario y ninguna unidad vendida en la ventana |
| `sobreinventario` | inventario y venta, con días de inventario ≥ `overstock_days` (60 por defecto) |
| `normal` | el resto |

## Endpoints

Los tres comparten los filtros:

| Filtro | Qué es |
| --- | --- |
| `co` | C.O. |
| `category`, `subcategory`, `line`, `manufacturer` | valores exactos de `consumo.productos` |
| `supplier` | código del proveedor comercial; se busca con `/commercial/suppliers` |
| `channel` | canal del cliente |
| `segments` | segmentos completos; se repite: `segments=bp&segments=bsp` |
| `warehouses` | bodegas sueltas por código, hasta 100; se repite |
| `overstock_days` | 60 por defecto |

`window_days` y `basis` ya no existen (2026-12-23): si una pantalla vieja los manda, se ignoran. La ventana es siempre de 30 días calendario.

| Método y ruta | Qué devuelve |
| --- | --- |
| `GET /inventory/summary?by=` | Una fila por C.O., bodega, categoría, subcategoría, línea, fabricante o proveedor, y el total nacional, con los filtros aplicados, el desglose, la ventana y la hora de la foto de inventario (`stock_taken_at`) |
| `GET /inventory/items` | Una fila por referencia y C.O. con inventario o venta; con `grain=bodega`, una por referencia y bodega elegida. Admite `status`, `q` (referencia o descripción), `sort` (`value`, `cost`, `days`, `qty`, `co`, `warehouse`, `sku`, `description`), `order`, `page` y `size` (≤ 200) |
| `GET /inventory/options` | C.O. activos, combinaciones de categoría, subcategoría y línea para filtros en cascada, fabricantes, canales, segmentos y bodegas (activas, o inactivas con inventario) con su C.O., segmento y si tienen inventario hoy |

`GET /inventory/options` también lo abren `odc-pendientes` y `compras-ingresadas`, cuyas vistas usan los mismos filtros (ver [`compras.md`](compras.md)).

Para bajar de una fila al detalle se llama a `GET /inventory/items` con los mismos filtros más el de la fila: `co`; `grain=bodega` y `warehouses`; o `category`, `supplier`, etc.

Cada fila de `GET /inventory/summary` trae:
- `key`, `name`, `co` (de la fila de un C.O. o una bodega) y `segment` (de una bodega);
- el inventario por segmento (`stock_by_segment`) y el de las bodegas elegidas (`stock`);
- la venta a costo (`cost`);
- los días de inventario en las dos bases (`days` en calendario, `working_days` en hábiles);
- las referencias con inventario;
- los conteos de agotadas, sobreinventario y sin venta, y el valor de los dos últimos.

Cada fila de `GET /inventory/items` trae el producto (proveedor, categoría, subcategoría, línea y fabricante), el inventario por segmento, las unidades, la venta a costo, las unidades vendidas, los días en la base pedida, el estado y la última venta.

## Lectura en vivo

- **Fuentes:**
  - `consumo.inventario_fecha` es la foto de SIESA. La refrescan `abastecimiento` y `inventario_intradia`, de lunes a sábado; está lista a las 07:00, 10:00, 14:00 y 16:00.
  - `consumo.ventas`, `consumo.bodegas`, `consumo.productos`, `consumo.clientes` y `consumo.centros_operacion`.
- **Tiempos medidos el 2026-12-07:**
  - la tabla por C.O. tarda entre 1,3 y 2,5 s, y con filtros de producto y canal hasta 3,6 s;
  - una página de referencias tarda unos 0,9 s;
  - las opciones tardan 0,2 s.
- **Caché:** cada respuesta se guarda `INVENTORY_CACHE_SECONDS` (600 s), así que la segunda consulta igual no va al DWH.
- **Límites:**
  - corren a lo sumo dos consultas a la vez, cada una con `INVENTORY_DWH_TIMEOUT_SECONDS` (25 s), antes del corte de 30 s del proxy;
  - si el DWH no responde, la API devuelve 503.
- **Trazabilidad:** cada consulta empieza con `/* plataforma:inventarios */`, visible en `pg_stat_activity`.

Configuración: `INVENTORY_DWH_TIMEOUT_SECONDS`, `INVENTORY_CACHE_SECONDS`, `INVENTORY_DEFAULT_WINDOW_DAYS` (30, la ventana fija), `INVENTORY_MAX_WINDOW_DAYS` y `INVENTORY_DEFAULT_OVERSTOCK_DAYS`.

## Validación (2026-12-07)

**Contra el tablero del área** (captura con 90 días), con los valores por defecto:

| C.O. | Días (área) | Días (plataforma) | Agotadas con venta (área) | Agotadas con venta (plataforma) |
| --- | --- | --- | --- | --- |
| Antioquia | 27 | 28 | 1.371 | 978 |
| Occidente | 35 | 35 | 372 | 360 |
| Centro | 33 | 33 | 454 | 441 |
| Costa | 35 | 35 | 329 | 309 |
| Oriente | 29 | 28 | 181 | 169 |

- La captura es de otra fecha.
- En Antioquia, las agotadas del área quedan entre dos reglas: todas las bodegas no promocionales dan 978, solo BP + BSP dan unas 1.480.

**Desgloses y bodegas sueltas** (Antioquia, 90 días):

| Consulta | Inventario | Venta a costo | Días | Agotadas |
| --- | --- | --- | --- | --- |
| BP + MDE25, por C.O. | $9.427 M | $30.362 M | 28 | 875 |
| BP + MDE25, por bodega: MDE1 principal | $8.846 M | $27.481 M | 29 | 834 |
| BP + MDE25, por bodega: MDE3 cava | $522 M | $2.880 M | 16 | 45 |
| BP + MDE25, por bodega: MDE25 cava Listo el Pollo | $60 M | $1 M | 7.112 | 1 |

Las tres bodegas suman lo mismo que la consulta por C.O.: $9.427 M de inventario y $30.362 M de venta.

**Contra UnoEE_Real** (dwh-agent): la foto de inventario se calcula con el mismo método que SIESA.
- Las referencias sin movimiento cuadran a $0,1 M.
- Lo que difiere son las entradas posteriores a la foto.

## Pendiente

- Confirmar con el área qué bodegas cuentan para «agotada» en Antioquia.
- El cierre de noviembre en `consumo.inventario_corte` tiene un error en Centro: −$452 M en la bodega BTA8, donde las referencias 25848, 25849 y 25850 quedaron a costo 0. No afecta este módulo, que lee la foto de hoy, pero sí el reparto del gasto de almacenamiento de Ventas y márgenes.
  - Causa (dwh-agent): el costo del mes es el del último movimiento del kardex, y unos sobrecostos con cantidad 0 lo dejan en 0.
  - El arreglo, ignorar esas líneas o tomar el cierre de costos del ERP, está por decidir.
