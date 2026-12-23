---
titulo: Ventas y márgenes
resumen: Qué cuenta como venta, venta a costo y margen bruto en la vista de Ventas y márgenes, cómo se reparten por C.O., bodega, grupo de producto y canal, y qué tan frescos están los datos.
modulos: [ventas-margenes]
orden: 110
---

La vista de Ventas y márgenes muestra la venta, la venta a costo y el margen bruto por día, mes o
año, con desglose por C.O., bodega, categoría, subcategoría, línea, fabricante, proveedor, canal o
referencia. Es de solo lectura y está encendida por defecto en BI y Abastecimiento. Todavía no trae
el gasto logístico ni el margen después de logística.

## Venta neta {#ventas-venta-neta}

- **Qué hace:** toma como venta el subtotal de cada línea facturada: neto de descuentos y antes de
  IVA. Las devoluciones restan, porque llegan con subtotal negativo.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (tarjetas, serie y desglose).
- **Cálculo:**
  ```formula
  venta = Σ subtotal de las líneas (las devoluciones restan)
  ```
- **Excepciones:**
  - Por defecto quedan fuera las líneas del SKU de descuentos comerciales NC530535: así sale la
    venta neta de la compañía. Ver [Descuentos comerciales](ventas-margenes.md#ventas-descuentos-comerciales).
  - Una fila del desglose o un período puede quedar negativo si las devoluciones superan la
    venta.
- **Desde:** 2026-12-07.

## Descuentos comerciales {#ventas-descuentos-comerciales}

- **Qué hace:** las líneas del SKU NC530535 (descuentos comerciales) se guardan marcadas aparte.
  Por defecto se excluyen; con la opción «incluir» la venta y el margen salen como en el tablero
  del área.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (filtro de descuentos comerciales).
- **Excepciones:**
  - Con descuentos incluidos la venta baja, porque esas líneas restan; la venta a costo es la
    misma con las dos opciones.
  - El Presupuesto comercial siempre las excluye (ver
    [Presupuesto comercial](presupuesto-comercial.md#presupuesto-venta-neta)).
- **Ejemplo:** abril de 2026: sin descuentos $29.274,6 M con margen 17,3 %; con descuentos
  $29.080,2 M con margen 16,7 %, igual que el tablero del área. La venta a costo es $24.217,0 M en
  los dos casos.
- **Desde:** 2026-12-07.

## Venta a costo y margen bruto {#ventas-margen-bruto}

- **Qué hace:** la venta a costo es el costo que el DWH trae en cada línea de venta. El margen
  bruto es la venta menos la venta a costo, en pesos y como porcentaje de la venta.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (tarjetas, serie y desglose).
- **Cálculo:**
  ```formula
  margen bruto = venta − venta a costo
  % margen = margen bruto / venta
  ```
- **Excepciones:**
  - Sin venta (0) no hay porcentaje de margen.
  - Es el margen de la factura: no suma apoyos de proveedores ni se recompone, a diferencia del
    Validador de pedidos o la Liquidación de apoyos.
  - Los totales de un grupo se calculan con las sumas de venta y costo del grupo, nunca
    promediando porcentajes.
- **Ejemplo:** abril de 2026 sin descuentos: ($29.274,6 M − $24.217,0 M) / $29.274,6 M = 17,3 %.
- **Desde:** 2026-12-07.

## C.O. y bodega de una venta {#ventas-co-y-bodega}

- **Qué hace:** atribuye cada venta al C.O. de la bodega que despachó, como en Inventarios.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (filtro y desglose por C.O. y por
  bodega).
- **Excepciones:**
  - Una línea sin bodega conserva el C.O. del documento.
  - Por defecto entran todas las bodegas. Los segmentos de Inventarios (principales, solicitudes
    puntuales, promocionales y otras) y las bodegas sueltas las acotan, hasta 100 bodegas sueltas.
  - Elegir los cuatro segmentos equivale a no filtrar, para no dejar fuera las líneas sin bodega
    (hay algunas de 2024).
  - En el desglose por bodega cada fila trae su C.O. y su segmento.
- **Desde:** 2026-12-07.

## Canal y grupos de producto {#ventas-canal-y-producto}

- **Qué hace:** el canal es el del cliente; la categoría, subcategoría, línea, fabricante,
  proveedor comercial y descripción salen del maestro de productos de la plataforma.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (filtros y desglose por canal,
  categoría, subcategoría, línea, fabricante, proveedor y referencia).
- **Excepciones:**
  - El canal es el que tenía el cliente el día en que se copió el mes, no el del día de la
    factura. Un mes que se vuelve a copiar toma el canal de ese día.
  - El grupo de producto es el de hoy en el maestro: si una referencia cambió de categoría, toda
    su historia sale en la categoría nueva.
  - Una venta de una referencia que no está en el maestro, o sin canal o sin bodega, sale como
    «Sin categoría», «Sin proveedor», «Sin referencia», «Sin canal», «Sin bodega»…
- **Desde:** 2026-12-07.

## Participación en el desglose {#ventas-participacion}

- **Qué hace:** cada fila del desglose muestra su parte de la venta del filtro completo.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (desglose y su descarga).
- **Cálculo:**
  ```formula
  participación = venta de la fila / venta total del filtro
  ```
- **Excepciones:**
  - Sin venta total no hay participación.
  - El desglose se ordena por venta, costo, margen, % margen, cantidad o código; las filas sin
    valor van al final.
  - La descarga (CSV con punto y coma y coma decimal) trae hasta 20.000 filas y el total al
    final.
- **Desde:** 2026-12-07.

## Período consultado {#ventas-periodo}

- **Qué hace:** se elige un año completo o un mes de ese año, en dos listas. Por defecto muestra
  el año en curso hasta hoy. La serie va por mes cuando se mira un año y por día cuando se mira
  un mes.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes, Compras ingresadas y ODC
  pendientes (en ODC pendientes, el año y el mes son los de la fecha de la orden).
- **Excepciones:**
  - El año o el mes en curso llegan hasta hoy. No se puede elegir un mes que no ha empezado.
  - En Ventas y márgenes nada va antes de enero de 2025, el inicio de la copia.
  - Inventarios no tiene filtro de fecha: es la foto de hoy contra la venta de los últimos 30
    días calendario.
- **Desde:** 2026-12-07. Año y mes en lugar del rango de días desde 2026-12-23.

## Frescura de los datos {#ventas-frescura}

- **Qué hace:** la vista lee una copia diaria de las ventas en la plataforma, nunca el DWH en
  vivo. La copia corre de lunes a sábado, cuando el DWH termina su carga de ventas (hacia las
  07:56), y vuelve a leer siempre el mes en curso y el anterior, por las facturas y devoluciones
  tardías.
- **Dónde aplica:** Ventas e inventarios › Ventas y márgenes (fecha «copiado hasta» y aviso de
  meses sin copiar).
- **Excepciones:**
  - Cada corrida copia además hasta 6 meses de historia que falten, desde enero de 2025
    (configuración del servidor; la cambia TI).
  - Un mes se reemplaza completo en cada copia: no quedan líneas a medias.
  - La vista avisa los meses del rango que todavía no están copiados; esos meses no suman.
  - «Copiado hasta» es el día de la última copia. Un domingo no hay copia nueva.
- **Desde:** 2026-12-07.
