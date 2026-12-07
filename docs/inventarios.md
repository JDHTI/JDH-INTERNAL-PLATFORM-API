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
- Las cifras (inventario, días, agotados, sobreinventario) cuentan **los segmentos elegidos**. Por defecto entran todos menos los promocionales.

**C.O.:** el de la bodega, tanto para el inventario como para la venta (la bodega que despachó: `ventas.cod_bodega` → `bodegas.co`). Así los dos lados miden lo mismo. Frente al C.O. del documento solo se mueven 006 (va a Occidente) y 007 (va a JDH Market Apartadó).

**Costo del inventario:** `costo_prom_tot_ins`, el costo promedio por instalación. Es el que muestran los reportes de SIESA y el único que tiene historia de cierre de mes.

**Venta a costo:**
- Sale de `consumo.ventas.costo` de la ventana. Las devoluciones restan.
- No cuenta el artículo de descuentos comerciales.
- La ventana son los días completos antes de hoy, porque la venta de hoy sigue entrando.

**Canal:** es el canal **actual** del cliente (`consumo.clientes.canal`). Solo filtra la venta: el inventario no tiene canal. Con un canal, los días de inventario dicen cuánto dura todo el inventario al ritmo de ese canal.

**Días de inventario** = inventario ÷ (venta a costo ÷ días de la ventana):
- **Días calendario** por defecto, como el tablero del área.
- **Días hábiles** a pedido (`basis=habiles`): lunes a sábado, sin festivos de Colombia.
- Sin venta a costo no hay días.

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
| `segments` | se repite: `segments=bp&segments=bsp` |
| `window_days` | 1 a 365, 90 por defecto |
| `overstock_days` | 60 por defecto |
| `basis` | `calendario` o `habiles` |

| Método y ruta | Qué devuelve |
| --- | --- |
| `GET /inventory/summary` | Una fila por C.O. y el total nacional, con los filtros aplicados, la ventana y la hora de la foto de inventario (`stock_taken_at`) |
| `GET /inventory/items` | Una fila por referencia y C.O. con inventario o venta. Admite `status`, `q` (referencia o descripción), `sort` (`value`, `cost`, `days`, `qty`, `co`, `sku`, `description`), `order`, `page` y `size` (≤ 200) |
| `GET /inventory/options` | C.O. activos, combinaciones de categoría, subcategoría y línea para filtros en cascada, fabricantes, canales y segmentos |

Cada fila de `GET /inventory/summary` trae:
- el inventario por segmento (`stock_by_segment`) y el de los segmentos elegidos (`stock`);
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

Configuración: `INVENTORY_DWH_TIMEOUT_SECONDS`, `INVENTORY_CACHE_SECONDS`, `INVENTORY_DEFAULT_WINDOW_DAYS`, `INVENTORY_MAX_WINDOW_DAYS` y `INVENTORY_DEFAULT_OVERSTOCK_DAYS`.

## Validación (2026-12-07)

**Contra el tablero del área** (captura con 90 días), con los valores por defecto:

| C.O. | Días (área) | Días (plataforma) | Agotadas con venta (área) | Agotadas con venta (plataforma) |
| --- | --- | --- | --- | --- |
| Antioquia | 27 | 28 | 1.371 | 1.001 |
| Occidente | 35 | 34 | 372 | 383 |
| Centro | 33 | 33 | 454 | 459 |
| Costa | 35 | 35 | 329 | 344 |
| Oriente | 29 | 28 | 181 | 191 |

- La captura es de otra fecha.
- En Antioquia, las agotadas del área quedan entre las dos reglas: todas las bodegas no promocionales dan 1.001, solo BP + BSP dan 1.484.

**Contra UnoEE_Real** (dwh-agent): la foto de inventario se calcula con el mismo método que SIESA.
- Las referencias sin movimiento cuadran a $0,1 M.
- Lo que difiere son las entradas posteriores a la foto.

## Pendiente

- Confirmar con el área qué bodegas cuentan para «agotada» en Antioquia.
- El cierre de noviembre en `consumo.inventario_corte` tiene un error en Centro: −$452 M en la bodega BTA8, donde las referencias 25848, 25849 y 25850 quedaron a costo 0. No afecta este módulo, que lee la foto de hoy, pero sí el reparto del gasto de almacenamiento de Ventas y márgenes. Se reportó a dwh-agent.
