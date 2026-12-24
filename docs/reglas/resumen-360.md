---
titulo: Resumen 360
resumen: Cómo se calculan el inventario, los días, el capital, las cuentas por pagar, las ventas y las compras de un período en una sola página, qué filtro afecta a cada cifra y qué falta por definir.
modulos: [resumen-360]
orden: 105
---

Resumen 360 reúne en una página las cifras de un año o de un mes. Las ventas, las ODC pendientes y
las compras salen de las mismas reglas de sus módulos, así que coinciden con ellos (ver
[Ventas y márgenes](ventas-margenes.md)). Es de solo lectura.

## Período y filtros {#resumen-periodo-filtros}

- **Qué hace:** muestra un año completo (por defecto el actual, hasta hoy) o un mes de ese año, y
  lo acota por C.O., producto, proveedor o canal.
- **Dónde aplica:** Resumen 360 › filtros.
- **Excepciones:**
  - C.O., categoría, subcategoría, línea, fabricante y proveedor comercial acotan el inventario,
    las ventas, las ODC y las compras.
  - El canal solo acota las ventas y los márgenes.
  - Las ODC pendientes son siempre la foto de hoy, sin importar el período.
  - Las cuentas por pagar y los días de pago son siempre nacionales: ningún filtro los cambia.
- **Desde:** 2026-12-24.

## Inventario a costo y vendible {#resumen-inventario}

- **Qué hace:** toma el inventario a costo del último corte del último mes del período: el de hoy
  si el mes está abierto, el cierre si ya terminó. El vendible quita lo que no está para la venta.
- **Dónde aplica:** Resumen 360 › inventario y gráfica por mes.
- **Cálculo:**
  ```formula
  inventario vendible = inventario a costo − bodegas promocionales − bodegas no vendibles
  ```
- **Excepciones:**
  - Las bodegas no vendibles se reconocen por su descripción: averías, devoluciones a proveedor,
    obsoletos, corta fecha, diferencias de inventario, no conformes y vencidos.
- **Desde:** 2026-12-24.

## Días de inventario {#resumen-dias-inventario}

- **Qué hace:** dice para cuántos días de venta alcanza el inventario vendible.
- **Dónde aplica:** Resumen 360 › días de inventario.
- **Cálculo:**
  ```formula
  días de inventario = inventario vendible / (venta a costo del período / días calendario del período)
  ```
- **Excepciones:**
  - Son días calendario, no hábiles.
  - Sin venta a costo en el período no se calcula.
- **Desde:** 2026-12-24.

## Capital comprometido {#resumen-capital-comprometido}

- **Qué hace:** suma lo que ya está en inventario y lo que está pedido a los proveedores.
- **Dónde aplica:** Resumen 360 › capital comprometido.
- **Cálculo:**
  ```formula
  capital comprometido = inventario a costo + ODC pendientes antes de IVA
  ```
- **Excepciones:**
  - Usa el inventario total, no solo el vendible.
- **Desde:** 2026-12-24.

## Cuentas por pagar y días de pago {#resumen-cuentas-por-pagar}

- **Qué hace:** muestra lo que se debe a proveedores nacionales (cuenta 2205) y del exterior
  (cuenta 2210) al último día del período, o a hoy si está abierto, y cuántos días de compras
  representa.
- **Dónde aplica:** Resumen 360 › cuentas por pagar y días de pago.
- **Cálculo:**
  ```formula
  días de pago = cuentas por pagar / (compras con IVA del período / días calendario del período)
  ```
- **Excepciones:**
  - Van con IVA, como en contabilidad.
  - No incluyen el leasing con bancos (2120) ni restan los anticipos (133005).
  - Si el DWH tarda en calcularlas, la página sale sin ellas y con un aviso: basta con recargar.
- **Desde:** 2026-12-24.

## Capital neto en inventario {#resumen-capital-neto}

- **Qué hace:** dice cuánto del inventario vendible no está financiado por los proveedores.
- **Dónde aplica:** Resumen 360 › capital neto.
- **Cálculo:**
  ```formula
  capital neto = inventario vendible − cuentas por pagar
  ```
- **Excepciones:**
  - Solo sale nacional, sin filtros de C.O., producto ni canal.
  - Mezcla inventario sin IVA con deuda con IVA; la página lo advierte.
- **Desde:** 2026-12-24.

## Ventas, margen y compras {#resumen-ventas-compras}

- **Qué hace:** muestra la venta neta, la venta a costo y el margen bruto del último mes del
  período y del período completo, y las compras ingresadas.
- **Dónde aplica:** Resumen 360 › tabla de márgenes y compras.
- **Cálculo:**
  ```formula
  margen bruto = venta neta − venta a costo
  % margen bruto = margen bruto / venta neta
  ```
- **Excepciones:**
  - La venta usa el C.O. de la bodega y el canal actual del cliente, como Ventas y márgenes.
  - Las compras suman las nacionales y la mercancía importada, sin devoluciones y antes de IVA.
  - El margen es antes de apoyos: el recompuesto todavía no se calcula.
- **Pendiente:** falta definir cómo separar los apoyos tácticos de las notas de proveedor (margen
  recompuesto), si el gasto logístico va con o sin OPL y cómo se reparte, y las mermas. De eso
  dependen el margen después de logística y el GMROI.
- **Desde:** 2026-12-24.
