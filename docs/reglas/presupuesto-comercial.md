---
titulo: Presupuesto comercial
resumen: Cómo se calculan la venta, el margen y los clientes de cada vendedor frente a su presupuesto, quién ve qué y cómo se cierra y se reabre un mes.
modulos: [presupuesto-comercial]
orden: 90
---

El tablero de Presupuesto comercial reemplaza la plantilla mensual de BI (PLANTILLA PRESUPUESTO).
Las cifras se comprobaron contra la plantilla de septiembre de 2026: los totales de 2025-09,
2026-06 y 2026-08 cuadran al peso.

## Venta neta del mes {#presupuesto-venta-neta}

- **Qué hace:** suma la venta del mes de cada sucursal de cliente: neta antes de IVA, con las
  devoluciones restando.
- **Dónde aplica:** Presupuesto comercial › tablero (columna de venta del mes, del promedio de 3
  meses y del mismo mes del año anterior) y descarga en Excel.
- **Cálculo:**
  ```formula
  venta del mes = Σ subtotal de las líneas con fecha dentro del mes, sin el SKU NC530535
  ```
- **Excepciones:**
  - Se excluye el SKU NC530535 (descuentos comerciales).
  - Las líneas sin SKU sí cuentan como venta: las filas de 2025 del C.O. 100 no lo traen.
  - No se filtra por concepto ni por estado del documento: las devoluciones restan.
  - El mes va del primer día al último, por la fecha de la línea.
- **Desde:** 2026-11-26. Piloto de BI contra la plantilla de septiembre de 2026.

## Margen real del vendedor {#presupuesto-margen-real}

- **Qué hace:** calcula el margen de la venta del mes sobre el costo de esas mismas líneas. No se
  recompone con apoyos de proveedores.
- **Dónde aplica:** Presupuesto comercial › tablero (margen del mes, del promedio y del año
  anterior).
- **Cálculo:**
  ```formula
  margen = (venta − costo) / venta
  ```
- **Excepciones:**
  - Sin venta (venta igual a 0) no hay margen.
  - El costo es el de las mismas líneas de la venta, con las mismas exclusiones.
- **Desde:** 2026-11-26.

## Clientes atendidos {#presupuesto-clientes}

- **Qué hace:** cuenta las sucursales de cliente del vendedor con venta neta positiva en el mes.
- **Dónde aplica:** Presupuesto comercial › tablero (columna de clientes).
- **Cálculo:**
  ```formula
  clientes = número de sucursales con venta neta del mes > 0
  ```
- **Excepciones:**
  - Cuenta sucursales, no NIT: un NIT con tres sucursales que compraron cuenta 3. Con sucursales
    cuadró en los 361 vendedor-mes comparables de la plantilla; con NIT, solo en 31.
  - Una sucursal cuyo mes neto es 0 o negativo (solo devoluciones) no cuenta, pero su venta sí
    resta.
- **Desde:** 2026-11-26.

## De quién es una venta {#presupuesto-vendedor-actual}

- **Qué hace:** asigna la venta de cada sucursal al **vendedor actual** de la sucursal en el
  maestro de clientes, no al vendedor que facturó. El equipo, la regional y la unidad de negocio
  salen del maestro de vendedores.
- **Dónde aplica:** Presupuesto comercial › tablero (filas por vendedor, grupos por regional,
  unidad y equipo).
- **Excepciones:**
  - La venta de una sucursal sin vendedor, o que no está en el maestro de clientes, va a la fila
    «Sin vendedor asignado». Se muestra aparte, nunca se esconde, y solo la ve quien ve a todos
    los vendedores.
  - En un mes abierto todo se recalcula con la asignación de hoy, también el promedio de 3 meses
    y el año anterior: así se compara igual con igual.
  - Un mes cerrado conserva la asignación que tenía al cerrarse (ver
    [Cierre y reapertura de un mes](presupuesto-comercial.md#presupuesto-cierre)).
  - Aparecen todos los vendedores activos del maestro que tienen unidad de negocio, aunque no
    tengan venta ni presupuesto, para poder diligenciarles el presupuesto.
- **Ejemplo:** en el piloto, con el vendedor actual de hoy la plantilla de septiembre cuadraba en
  47 de 113 vendedores; con la asignación del 2026-09-04, en 81. El resto era rotación de
  clientes anterior a esa fecha.
- **Desde:** 2026-11-26. Decisión de BI: la venta va al vendedor actual, como en la plantilla.

## Promedio de los tres meses anteriores {#presupuesto-promedio-tres-meses}

- **Qué hace:** muestra el promedio simple de venta, margen y clientes de los tres meses
  anteriores, contando solo los meses en que el vendedor vendió, como el PROMEDIO de Excel que
  salta las celdas vacías.
- **Dónde aplica:** Presupuesto comercial › tablero (cifras del promedio de 3 meses) y plantilla
  del presupuesto (columna de referencia VENTA PROMEDIO 3 MESES).
- **Cálculo:**
  ```formula
  meses que cuentan = de los 3 meses anteriores, los que tienen venta o clientes distintos de 0
  venta promedio = Σ venta / meses que cuentan
  margen promedio = Σ margen de cada mes / meses con margen
  clientes promedio = Σ clientes / meses que cuentan
  ```
- **Excepciones:**
  - Los meses son los tres anteriores al del tablero: para septiembre, junio, julio y agosto.
  - El margen promedio es el promedio simple de los márgenes mensuales, no ponderado por venta.
  - Los clientes promedio pueden quedar con decimales.
  - Un mes con solo devoluciones (venta negativa) cuenta como mes con venta.
- **Ejemplo:** venta de 30, 0 y 50 millones en junio, julio y agosto: el promedio es 40 millones
  (julio no cuenta).
- **Desde:** 2026-11-26.

## Mismo mes del año anterior {#presupuesto-anio-anterior}

- **Qué hace:** muestra la venta, el margen y los clientes del mismo mes un año antes, con la
  asignación de clientes de hoy en un mes abierto.
- **Dónde aplica:** Presupuesto comercial › tablero (cifras del año anterior) y plantilla del
  presupuesto (columna de referencia VENTA MISMO MES AÑO ANTERIOR).
- **Desde:** 2026-11-26.

## Recaudo del mes {#presupuesto-recaudo}

- **Qué hace:** suma lo recaudado a los clientes de cada vendedor en el mes, hasta el día
  anterior, y lo compara con el presupuesto de recaudo. Solo cuentan dos cuentas contables y tres
  tipos de documento.
- **Dónde aplica:** Presupuesto comercial › tablero (KPI de recaudo y columna de recaudo) y
  descarga en Excel ($ RECAUDO y % CUMPL. RECAUDO, al final).
- **Cálculo:**
  ```formula
  recaudo del mes = Σ (créditos − débitos) de las cuentas 130505 y 280505
                    en documentos RC, RCI y NCC con fecha del documento dentro del mes
  cumplimiento de recaudo = recaudo del mes / presupuesto de recaudo
  ```
  - **130505:** Nacionales (la cartera de los clientes).
  - **280505:** Anticipos clientes.
- **Excepciones:**
  - Una consignación por identificar entra a la cuenta 238080 y **no cuenta** todavía. Cuenta
    cuando un NCC o un RCI la pasa a la cuenta del cliente, en el mes de ese documento.
  - Manda la **fecha del documento**, no la fecha en que se recibió la plata.
  - No cuentan los documentos anulados ni otros tipos de documento.
  - El recaudo va al **vendedor actual** de la sucursal, igual que la venta. El de clientes sin
    vendedor va a «Sin vendedor asignado».
  - Un vendedor puede tener recaudo sin venta en el mes.
  - Se copia con la venta, en la misma tarea diaria.
  - Un mes cerrado guarda el recaudo de cada corte en su foto: los cerrados antes del cambio
    conservan la cifra con la que se cerraron. Los meses abiertos se recalculan con esta regla, y
    también el promedio y el año anterior con los que se comparan.
- **Ejemplo:** en noviembre de 2026 los RC sumaron 26.566 millones en 130505 y 5 millones en
  280505, los NCC 5.926 y los RCI 580: recaudo de 33.077 millones.
- **Desde:** 2026-12-23. Antes (desde 2026-12-17) sumaba el valor recibido de todos los recibos de
  caja por fecha de recaudo: noviembre daba 34.466 millones.

## Cumplimiento, variación y margen contra presupuesto {#presupuesto-indicadores}

- **Qué hace:** compara cada vendedor con su presupuesto y con el año anterior.
- **Dónde aplica:** Presupuesto comercial › tablero (cumplimiento, % var. venta LY, margen
  contra presupuesto y KPI de margen, clientes y recaudo).
- **Cálculo:**
  ```formula
  cumplimiento = venta del mes / presupuesto de venta
  % var. venta LY = presupuesto de venta / venta del mismo mes del año anterior − 1
  margen contra presupuesto = margen real − presupuesto de margen   (0,01 = un punto)
  cumplimiento de margen = margen real / presupuesto de margen
  cumplimiento de clientes = clientes con compra / presupuesto de clientes
  desfase de clientes = clientes con compra − presupuesto de clientes
  ```
- **Excepciones:**
  - Sin presupuesto de venta (vacío o 0) no hay cumplimiento ni variación.
  - Sin venta del año anterior no hay variación.
  - Sin margen real o sin presupuesto de margen no hay diferencia de margen.
  - Cada cumplimiento necesita su presupuesto: sin él (vacío o 0) no hay cumplimiento.
  - El cumplimiento compara la venta acumulada del mes con el presupuesto del mes completo: el
    tablero no prorratea por días hábiles ni proyecta el cierre del mes.
- **Ejemplo:** presupuesto de 120 millones, venta del mismo mes del año anterior de 100 millones
  y venta a la fecha de 90 millones: variación 20 % y cumplimiento 75 %. Margen de 16,20 % con
  presupuesto de 17,00 %: −0,80 puntos y cumplimiento de margen 95,29 %.
- **Desde:** 2026-11-26. Cumplimiento de margen, clientes y recaudo desde 2026-12-17.

## Precisión de las cifras {#presupuesto-precision}

- **Qué hace:** los márgenes, cumplimientos y variaciones se calculan con seis decimales de la
  fracción y se muestran con **dos decimales** (16,46 %, −0,80 pts).
- **Dónde aplica:** Presupuesto comercial › tablero, KPI, descarga en Excel y plantilla.
- **Excepciones:**
  - Hasta el 2026-12-16 se mostraba un decimal. Con un decimal, el margen de una regional no
    cuadraba al ponderar los márgenes ya redondeados de sus equipos: en diciembre de 2026,
    Centro mostraba 16,5 % y el ponderado de sus equipos redondeados daba 16,49 %. El cálculo
    del servidor era el mismo (16,4601 % en los dos casos); la diferencia era solo de
    presentación.
  - Los pesos se muestran sin decimales.
- **Desde:** 2026-12-17.

## Totales por equipo, regional, unidad y compañía {#presupuesto-totales}

- **Qué hace:** suma las filas de cada grupo como lo hace la plantilla de BI: venta, clientes,
  recaudo y presupuestos se suman; los márgenes se ponderan.
- **Dónde aplica:** Presupuesto comercial › tablero (KPI, subtotales regional › equipo ›
  vendedor y grupos) y descarga en Excel.
- **Cálculo:**
  ```formula
  margen real del grupo = Σ(venta × margen) / Σ venta
  presupuesto de margen del grupo = Σ(presupuesto de venta × presupuesto de margen) / Σ presupuesto de venta
  ```
- **Excepciones:**
  - En cada ponderación solo entran las filas que tienen los dos valores.
  - El margen de un equipo nunca es el promedio simple de sus vendedores.
  - Un equipo que aparece en dos regionales da dos subtotales.
  - Las filas se ordenan por regional, equipo y nombre del vendedor; «Sin vendedor asignado» va
    al final.
- **Desde:** 2026-11-26.

## Diligenciar el presupuesto {#presupuesto-diligenciar}

- **Qué hace:** guarda por vendedor y mes cuatro valores independientes: venta, margen, clientes
  y recaudo. Se puede llenar uno y dejar los otros vacíos.
- **Dónde aplica:** Presupuesto comercial › edición en el tablero y carga de la plantilla.
- **Excepciones:**
  - El margen va como fracción entre −1 y 1. En el Excel se acepta 0,18, 18 % o 18: un valor
    mayor que 1 se toma como puntos y se divide entre 100.
  - Venta, clientes y recaudo no pueden ser negativos; los clientes van en números enteros.
  - En el Excel una celda vacía deja el valor como está y las filas que empiezan por TOTAL se
    saltan. Una fila se busca por CÓDIGO VENDEDOR; sin código, por el nombre (sin tildes ni
    mayúsculas), con una advertencia del código encontrado. Un nombre repetido en el maestro no
    se carga.
  - La carga primero simula y luego aplica. Un vendedor fuera del maestro o fuera del alcance de
    quien carga queda como problema y no se carga.
  - Si otra persona cambió el presupuesto de ese vendedor después de que se leyó, el cambio se
    rechaza para no pisarlo.
  - Un mes cerrado no se edita: hay que reabrirlo.
  - Cada cambio queda en el historial: valor anterior y nuevo, origen (manual o archivo), nota,
    quién y cuándo.
  - Los meses van desde 2026-01 hasta el mes siguiente al actual, para preparar el presupuesto
    por adelantado (2026-01 es configuración del servidor).
- **Desde:** 2026-11-26.

## Quién ve y quién diligencia {#presupuesto-alcance}

- **Qué hace:** cada persona ve solo los vendedores de su alcance de ventas: BI, el call center,
  los directores de Comercial, el líder o responsable de Comercial y los administradores ven
  todos; un coordinador del maestro comercial ve los vendedores activos de su equipo; un vendedor
  se ve a sí mismo.
- **Dónde aplica:** Presupuesto comercial › tablero, plantilla, historial y descarga.
- **Excepciones:**
  - Quien no está vinculado a ningún código de vendedor ni de coordinador no ve vendedores.
  - Ver pide el permiso de lectura de Presupuesto comercial; diligenciar, cargar el Excel,
    ocultar vendedores y sincronizar las ventas piden el de gestión. Por defecto los tienen BI y
    Comercial.
  - Nadie diligencia el presupuesto de un vendedor fuera de su alcance.
  - «Sin vendedor asignado» solo lo ve quien ve todos los vendedores.
  - Las opciones de filtro (regional, unidad, equipo, vendedor) salen de todo el alcance de la
    persona, no solo de las filas filtradas.
- **Desde:** 2026-11-26.

## Vendedores ocultos {#presupuesto-vendedores-ocultos}

- **Qué hace:** saca del tablero a vendedores que quedaron en el maestro sin nada que
  presupuestar (inactivos, zonas retiradas). Es una sola lista para todos y para todos los meses,
  y siempre se arma a mano.
- **Dónde aplica:** Presupuesto comercial › tablero (apartado de ocultos).
- **Excepciones:**
  - Un oculto sin movimiento en el mes sale de la tabla, los totales, los grupos, los filtros, la
    plantilla y el cierre.
  - Movimiento es venta o devolución en el mes, o algún campo de presupuesto. El promedio de 3
    meses y el año anterior son historia y no cuentan: ocultar un canal retirado también saca su
    año anterior de los totales.
  - Si el oculto vende o recibe presupuesto, vuelve a contar en todo y aparece marcado como
    oculto.
  - Un mes cerrado es su foto y no tiene apartado de ocultos.
- **Desde:** 2026-12-11.

## Cierre y reapertura de un mes {#presupuesto-cierre}

- **Qué hace:** cerrar un mes congela su foto: cada fila con sus tres cortes (mes, promedio y año
  anterior) y su presupuesto, el equipo, la regional y la unidad de cada vendedor, y la
  asignación cliente → vendedor de cada sucursal que vendió ese mes. Una reasignación posterior
  ya no lo cambia. Reabrir descarta la foto y el mes vuelve a calcularse en vivo.
- **Dónde aplica:** Presupuesto comercial › cerrar y reabrir el mes.
- **Excepciones:**
  - Solo cierran y reabren los líderes o responsables de las áreas BI y Comercial, y los
    administradores de la plataforma. Ningún permiso del módulo lo da (las áreas son
    configuración del servidor).
  - Solo se cierra un mes terminado (pasó su último día) y cuyas ventas ya se copiaron del DWH.
  - Desde el 2026-12-21, cerrar también congela [Seguimiento de ventas](seguimiento-ventas.md):
    por eso exige el detalle de ventas de los 5 meses de sus cortes (el mes, los 3 anteriores y el
    mismo mes del año anterior). Si falta alguno, dice cuál y pide sincronizar.
  - Si el presupuesto cambia, o las ventas se copian de nuevo, mientras se cierra, el cierre se
    rechaza y hay que intentarlo de nuevo.
  - Los vendedores ocultos sin movimiento no entran en la foto.
  - Un mes cerrado no se puede editar ni vuelve a copiar sus ventas del DWH.
- **Desde:** 2026-11-26.

## Copia de las ventas desde el DWH {#presupuesto-copia-ventas}

- **Qué hace:** el tablero no consulta el DWH en vivo: lee una copia por mes y sucursal que hace
  una tarea diaria, de lunes a sábado, después de la carga de ventas del día.
- **Dónde aplica:** Presupuesto comercial › tablero (meses sin copiar y botón de sincronizar).
- **Excepciones:**
  - Cada corrida copia el maestro de vendedores, el mes en curso, el mes anterior si no está
    cerrado y los meses de historia que falten (desde un año antes de 2026-01, para comparar con
    el año anterior), hasta 24 por corrida (configuración del servidor).
  - Los meses ya copiados no se vuelven a leer, salvo el mes en curso y el anterior.
  - Desde el 2026-12-21 la copia trae la venta por sucursal, referencia y C.O. (el detalle de
    Seguimiento de ventas) y la venta por sucursal del tablero es su suma, así que cuadran. Los
    meses copiados antes se vuelven a copiar una vez para traer su detalle, también los cerrados: su
    tablero sigue siendo la foto del cierre, y solo se actualiza la venta con que otros meses se
    comparan con ellos.
  - Si una lectura del DWH trae menos de la mitad de la venta ya copiada (el DWH estaba cargando), se
    descarta y el mes conserva su copia.
  - Quien gestiona el módulo puede sincronizar a pedido; corre en segundo plano y no se puede
    lanzar otra mientras una esté en cola o en curso.
  - El tablero lista los meses que todavía no se han copiado.
- **Desde:** 2026-11-26.
