# Ventas y márgenes

Vista de la sección **«Ventas e inventarios»** (2026-12-07). Muestra venta, venta a costo y margen bruto por día, mes o año, con desglose por C.O., bodega, categoría, subcategoría, línea, fabricante, proveedor, canal o referencia.

- La API está en `app/modules/sales`, bajo `/api/v1/sales`.
- La vista lee una **copia diaria** en la plataforma (`sales_daily`), nunca el DWH en vivo. Leer en vivo un año por mes tardaba 36 s; desde la copia, la vista responde entre 0,1 y 1 s.
- **Por venir:** el gasto logístico y el margen después de logística. Se suman cuando el área defina los rubros del gasto contable (ver «Pendiente»).

## Permisos

| Clave | Áreas por defecto | `read` | `manage` |
| --- | --- | --- | --- |
| `ventas-margenes` | BI y Abastecimiento | `/sales/*`, las opciones de filtros (`/inventory/options`) y el buscador de proveedores (`/commercial/suppliers`) | — |

## La copia (`sales-margins-sync`)

**Cuándo corre:** lunes a sábado, después de la secuencia `reporte_ventas`.

**Qué copia** en cada corrida:
- El **mes en curso y el anterior**, que se vuelven a leer por facturas y devoluciones tardías.
- Hasta `SALES_MONTHS_PER_RUN` (6) **meses que falten**, desde `SALES_START_DATE` (2025-01-01). Con 24 meses de historia, la carga completa toma 4 corridas.
- Las bodegas (con su C.O. y segmento) y los nombres de los C.O.

**Grano:** día × C.O. × bodega que despachó × referencia (`producto_key`) × canal del cliente × marca de descuento comercial, con venta, costo, cantidad y líneas.
- Un mes son unas 100.000 filas: se lee del DWH en 7 a 22 s y se guarda en unos 4 s.
- Cada mes se reemplaza completo en una transacción.
- `sales_daily_loads` registra los meses copiados.

**Para ver la carga:** `GET /sales/status` lista los meses copiados y los que faltan. La vista también avisa los meses del rango sin copiar (`missing_months`).

Configuración: `SALES_START_DATE`, `SALES_MONTHS_PER_RUN`, `SALES_DWH_TIMEOUT_SECONDS` (300) y `SALES_MAX_RANGE_DAYS` (1100).

## Reglas

**Cifras:**
- **Venta:** `subtotal` de `consumo.ventas`, neta de descuentos y antes de IVA; las devoluciones restan.
- **Venta a costo:** `costo`.
- **Margen bruto:** venta − venta a costo. Se da también como porcentaje sobre la venta.

**Descuentos comerciales** (`NC530535`). Se copian marcados aparte.

| `discounts` | Qué hace | Abril 2026 |
| --- | --- | --- |
| `excluir` (por defecto) | Venta neta de la compañía | $29.274,6 M, margen 17,3 % |
| `incluir` | Como el tablero del área | $29.080,2 M, margen 16,7 % ($4.863 M, igual que el tablero) |

La venta a costo es la misma con las dos opciones: $24.217,0 M.

**C.O.:** el de la bodega que despachó, como en Inventarios. Una línea sin bodega conserva el C.O. del documento.

**Bodegas:** por defecto entran todas. Los mismos segmentos (BP, BSP, promocional, otras) y bodegas sueltas de Inventarios las acotan. Los cuatro segmentos juntos equivalen a no filtrar, para no dejar fuera las líneas sin bodega (algunas de 2024).

**Canal:** el canal del cliente el día en que se copió el mes. Un mes que se vuelve a copiar toma el canal de ese día.

**Producto:** categoría, subcategoría, línea, fabricante, proveedor comercial, referencia y descripción salen del maestro de productos que la plataforma ya copia (`products`, `commercial_suppliers`). Una referencia que no está en el maestro sale sin valor: «Sin categoría», «Sin referencia»…

## Endpoints (`/api/v1/sales`)

Filtros comunes:

| Filtro | Qué es |
| --- | --- |
| `year`, `month` | el filtro de la pantalla (2026-12-23): un año completo (por defecto el actual, hasta hoy) o un mes de ese año; un mes sin año es del año actual. Ganan sobre `since` y `until` |
| `since`, `until` | días; por defecto, del 1 de enero a hoy; hasta 1.100 días y no antes del inicio de la copia. La pantalla ya no los usa |
| `co` | C.O. |
| `segments`, `warehouses` | segmentos completos y bodegas sueltas; se repiten |
| `category`, `subcategory`, `line`, `manufacturer` | valores del producto |
| `supplier` | código del proveedor comercial |
| `channel` | canal del cliente |
| `reference` | una referencia exacta |
| `discounts` | `excluir` o `incluir` |

| Método y ruta | Qué devuelve |
| --- | --- |
| `GET /summary?grain=dia\|mes\|anio` | Las tarjetas (venta, costo, margen, % margen, cantidad y líneas) y la serie por período (`2026-04-03`, `2026-04` o `2026`), más `copied_until` y `missing_months`. Sin `grain`, la serie va por día si se eligió un mes y por mes si no |
| `GET /breakdown?by=&sort=&order=&page=&size=` | Una página del desglose por `co` (por defecto), `bodega`, `categoria`, `subcategoria`, `linea`, `fabricante`, `proveedor`, `canal` o `referencia`. Cada fila trae su participación en la venta (`share`); en bodega, también su C.O. y segmento. Orden por `sales`, `cost`, `margin`, `margin_pct`, `qty` o `key`; `size` ≤ 500 |
| `GET /breakdown/export` | CSV del desglose (hasta 20.000 filas) con el total al final: `;`, coma decimal, UTF-8 con BOM |
| `GET /status` | Meses copiados y meses que faltan |

**Ver por mes y por referencia a la vez:** se pide `summary` con `reference=` y `year=`, o `breakdown` con `year` y `month`.

## Validación (2026-12-07)

Abril y noviembre de 2026 copiados del DWH real a una base de prueba:

| Mes | Venta sin descuentos | Venta con descuentos | Venta a costo |
| --- | --- | --- | --- |
| Abril | $29.274,6 M | $29.080,2 M | $24.217,0 M |
| Noviembre | $30.194,9 M | — | $25.304,6 M |

- Las cifras de abril cuadran con UnoEE (validado por dwh-agent) y con el tablero del área.
- **Abril por C.O.:** Antioquia $12.972 M (16,5 %) y Centro $7.741 M (20,0 %).
- **Abril por bodega:** la principal de Medellín $11.159 M (17,9 %).
- **Abril por canal:** Restaurantes $12.060 M (41 % de la venta).

## Pendiente

- **Gasto logístico y margen después de logística.** El gasto está en el DWH (`consumo.movimientos_auxiliares`) y cuadra con UnoEE al peso. Falta que el área defina:
  - qué cuentas o centros de costo forman distribución y administración, y cuáles almacenamiento;
  - cómo se trata el OPL, que son los servicios logísticos que JDH presta a terceros.

  El reparto por C.O. usará la venta a costo (distribución, administración y abastecimiento) y el inventario al cierre del mes (almacenamiento). Antes hay que corregir en el DWH el costo 0 de los cierres con sobrecostos.
- **Descuentos comerciales:** confirmar si la vista los muestra por defecto incluidos, como el tablero del área, o excluidos, como la regla de venta neta.
