---
titulo: Seguimiento de ventas
resumen: Qué vendió cada vendedor en el mes, por los campos que cada persona elige, cómo se calcula cada medida, quién ve qué y qué se congela al cerrar el presupuesto.
modulos: [seguimiento-ventas]
orden: 95
---

Seguimiento de ventas es la extensión de [Presupuesto comercial](presupuesto-comercial.md): el mismo
mes, los mismos cortes y el mismo alcance, con el detalle de la venta. El presupuesto dice cuánto
vendió cada vendedor; esta vista dice qué vendió y a quién.

## Desglose por niveles {#seguimiento-niveles}

- **Qué hace:** por defecto trae toda la venta del mes del alcance de quien mira, y cada persona la
  clasifica con hasta 3 niveles, en el orden que quiera. Los mismos campos sirven como filtro, con
  varios valores a la vez.
- **Dónde aplica:** Seguimiento de ventas › tabla y filtros.
- **Cálculo:**
  ```formula
  Venta: C.O.
  Cliente: cliente (NIT), sucursal, canal, unidad de negocio, grupo empresarial, ciudad,
           departamento, zona logística
  Vendedor: vendedor, equipo, regional
  Proveedor: proveedor comercial del producto
  Producto: producto, categoría, subcategoría, línea, sublínea, grupo, marca
  ```
- **Excepciones:**
  - Lo que el maestro no tiene sale como «(sin dato)»: nunca se descarta, para que los niveles
    sumen el total.
  - Se listan las filas con venta en cualquiera de los cortes. Un cliente que compró el año
    anterior y no este mes aparece con variación de −100 %.
  - El C.O. es el de la bodega que despachó y, si no tiene, el de la factura, como en
    [Ventas y márgenes](ventas-margenes.md).
  - El canal, la ciudad, la categoría y los demás datos del cliente y del producto son los de hoy,
    también en un mes cerrado.
- **Ejemplo:** con cliente → proveedor, la columna de referencias dice cuántas referencias de cada
  proveedor se le vendieron a cada cliente. Con solo proveedor, la de clientes dice a cuántas
  sucursales llegó.
- **Desde:** 2026-12-21.

## Venta, margen y comparaciones {#seguimiento-medidas}

- **Qué hace:** calcula cada fila con las reglas de Presupuesto comercial: la venta neta sin los
  descuentos comerciales y el margen sin recomponer con apoyos.
- **Dónde aplica:** Seguimiento de ventas › columnas de la tabla.
- **Cálculo:**
  ```formula
  venta = Σ subtotal del mes, sin el SKU NC530535
  venta año anterior = la del mismo mes del año anterior
  variación = venta / venta año anterior − 1
  margen = (venta − costo) / venta
  promedio mes = venta de los 3 meses anteriores / meses en que esa fila vendió
  promedio día = venta / días hábiles transcurridos del mes
  ```
- **Excepciones:**
  - Sin venta el año anterior (o con solo devoluciones) no hay variación.
  - El promedio mes de un vendedor es el mismo del presupuesto. El de un total puede diferir un poco
    del tablero, que suma los promedios de cada vendedor, si alguno no vendió un mes.
  - Los días hábiles van de lunes a sábado sin festivos, y el último día del mes siempre cuenta: el
    mismo ritmo del presupuesto.
- **Ejemplo:** una fila que vendió 900, 0 y 600 en los 3 meses anteriores promedia 750.
- **Desde:** 2026-12-21. Decisión del 2026-12-21: el promedio divide por los meses con venta de la
  fila.

## Número de referencias, clientes y proveedores {#seguimiento-conteos}

- **Qué hace:** cuenta cuántas referencias, sucursales de cliente y proveedores distintos tuvieron
  venta en cada fila, este mes y el mismo mes del año anterior.
- **Dónde aplica:** Seguimiento de ventas › columnas de referencias, clientes y proveedores.
- **Cálculo:**
  ```formula
  referencias = número de referencias con venta neta > 0 dentro de la fila
  ```
- **Excepciones:**
  - Una referencia que en el mes solo tuvo devoluciones, o quedó en 0 o menos, no cuenta. Su venta sí
    resta.
  - Los clientes son sucursales, no NIT, como en el presupuesto.
  - Los conteos no se suman entre filas: una referencia vendida a dos clientes cuenta en los dos y
    una sola vez en el total.
- **Desde:** 2026-12-21.

## Avance contra el presupuesto {#seguimiento-avance}

- **Qué hace:** muestra la venta, el margen y los clientes del mes frente al presupuesto de los
  vendedores filtrados, con las mismas cifras del tablero de Presupuesto comercial.
- **Dónde aplica:** Seguimiento de ventas › tarjetas de avance.
- **Excepciones:**
  - Solo lo cambian los filtros de vendedor, equipo y regional. El presupuesto es por vendedor: no se
    reparte por proveedor, cliente ni producto.
  - Los vendedores ocultos sin movimiento en el mes no cuentan, igual que en el tablero.
- **Desde:** 2026-12-21.

## Quién ve qué {#seguimiento-alcance}

- **Qué hace:** todo miembro de BI y de Comercial con un rol entra, sin concederle el permiso. Cada
  uno ve solo los vendedores de su [alcance](presupuesto-comercial.md#presupuesto-alcance): BI, los
  directores y los líderes ven todos; un coordinador, su equipo; un vendedor, a sí mismo.
- **Dónde aplica:** Seguimiento de ventas › tarjetas, tabla y opciones de los filtros.
- **Excepciones:**
  - Filtrar por un cliente de otro vendedor no muestra nada, y sus clientes tampoco salen en las
    listas de los filtros.
  - «Sin vendedor asignado» solo lo ve quien ve todos los vendedores.
  - Quien no está vinculado a ningún código de vendedor ni de coordinador no ve ventas.
- **Desde:** 2026-12-21.

## Cierre del mes {#seguimiento-cierre}

- **Qué hace:** cuando se [cierra el mes](presupuesto-comercial.md#presupuesto-cierre) en Presupuesto
  comercial, su seguimiento queda congelado: la venta de ese mes no se vuelve a copiar y se guarda
  quién tenía cada cliente en los 5 meses de sus cortes. Reabrir el mes lo devuelve a la asignación de
  hoy.
- **Dónde aplica:** Seguimiento de ventas › meses cerrados.
- **Excepciones:**
  - Un mes abierto usa la asignación de hoy en todos sus cortes, para comparar igual con igual.
  - En los meses cerrados antes del 2026-12-21, los clientes del mes tienen el vendedor de la foto del
    presupuesto y los que solo aparecen en las comparaciones, el de hoy. La pantalla lo avisa. Su
    detalle se copió después del cierre, así que puede diferir un poco del tablero; y si el vendedor
    de hoy no estaba en esa foto, la venta de comparación de su cliente no se muestra.
  - Un mes cuyo detalle no se ha copiado se avisa: su cifra falta, no es 0.
- **Desde:** 2026-12-21.
