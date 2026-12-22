---
titulo: Maestros
resumen: Reglas de los maestros generales que lleva BI (proveedores comerciales y legales, clientes y productos), los márgenes y el impuesto al licor de cada producto, el histórico y el análisis de alzas, su comunicado y su cargue a SIESA, y la actualización a pedido de los maestros.
modulos: [maestros, actualizacion-maestros, productos-margenes, productos-alzas, productos-analisis-alzas, productos-lotes-alzas, productos-cambios-precio]
orden: 100
---

Los maestros generales son copias del DWH que la plataforma enriquece con datos propios: los
márgenes del producto, el impuesto al licor y el histórico de alzas. De aquí los toman el
Cotizador, Actualización de listas, Listas principales, el Validador de pedidos y el Maestro de
apoyos (ver [Costos y márgenes](costos-y-margenes.md)).

## Maestros generales y su copia {#maestros-generales}

- **Qué hace:** ofrece cuatro maestros, cada uno con su página: proveedores comerciales,
  proveedores legales, clientes y productos. Cada área ve los que un administrador le activa; BI
  los tiene todos. Los datos son una copia del DWH que se refresca sola.
- **Dónde aplica:** Maestros › Proveedores comerciales, Proveedores legales, Clientes y Productos.
- **Excepciones:**
  - Clientes y proveedores se copian todos los días después de la carga de identidad del DWH
    (hacia las 03:42). Productos, de lunes a sábado después de la carga de ventas (hacia las
    07:56). Para no esperar está
    [Actualización a pedido](maestros.md#maestros-actualizacion-a-pedido).
  - Un registro que desaparece del DWH queda inactivo, no se borra.
  - Las listas muestran primero los activos y al final los inactivos. Un cliente o un proveedor
    legal está activo cuando su estado y el de su sucursal son activos.
  - El cliente trae el equipo y la clase de equipo de su vendedor actual, que salen del
    [Maestro de vendedores](maestro-vendedores.md).
  - Un proveedor comercial agrupa productos y muestra los NIT legales a los que se les compra.
    BI confirma cuáles valen y cuál es el principal, que debe estar entre los confirmados.
- **Desde:** 2026-11-24. Decisión de BI: estos cuatro son el estándar de maestros generales.

## Quién ve y quién edita {#maestros-quien-ve-que}

- **Qué hace:** tener el módulo Maestros con Productos da solo el catálogo. Los márgenes y cada
  vista de alzas tienen su propio permiso, que se da rol por rol.
- **Dónde aplica:** Maestros › Productos (columnas de margen y vistas de alzas).
- **Excepciones:**
  - Productos: márgenes. Ve los márgenes, el impuesto al licor, la plantilla de márgenes y la
    lista de precios de empleados. Sin él, los márgenes y el impuesto llegan vacíos y sus filtros
    no se aplican.
  - Productos: histórico de alzas; Productos: análisis de alzas; Productos: lotes de cargue. Cada
    uno abre su vista.
  - Productos: márgenes está encendido por defecto en BI, Abastecimiento y Comercial; en
    Comercial lo tienen los directores y los coordinadores, no los asesores.
  - Las tres vistas de alzas, con sus costos, son solo de BI y Abastecimiento: Comercial no las
    puede tener, ni encendidas desde el panel ni con un permiso guardado antes. Sus directores y
    coordinadores ven [Cambios de precio](maestros.md#alzas-cambios-precio), sin costos.
  - Editar productos, observaciones de margen y proveedores, y subir el archivo de márgenes, es
    para quien gestiona Maestros en BI, o un administrador. Los márgenes por canal se cambian en
    [Ajuste de márgenes](ajuste-margenes.md).
  - Gestionar el histórico de alzas (subir el libro, poner la fecha de SIESA, generar, confirmar
    o anular lotes) es para quien gestiona Maestros en BI o Acumulado de alzas en Abastecimiento.
    Las vistas de Abastecimiento Acumulado de alzas y Alzas de proveedor leen el mismo histórico.
- **Desde:** 2026-12-04. Decisión de BI: los márgenes y los costos de las alzas no son para los
  asesores comerciales. Desde 2026-12-15 los costos de las alzas tampoco son para los
  directores ni los coordinadores de Comercial.

## Márgenes del producto {#maestros-margenes-producto}

- **Qué hace:** cada producto tiene un margen óptimo por lista de unidad de negocio: Food service
  (Lista 1), Mayoristas, Masivo Food y Market Apartadó, guardados como fracción (0,18 = 18 %).
  Desde 2026-12-17 esos márgenes salen de [Ajuste de márgenes](ajuste-margenes.md): el margen
  del proveedor corregido por excepciones. En el maestro de productos son de solo lectura y
  muestran la regla de la que salen. Cuál le toca a cada cliente o lista está en
  [Costos y márgenes](costos-y-margenes.md#margen-objetivo-por-canal).
- **Dónde aplica:** Maestros › Productos (márgenes); los usan el Cotizador, Actualización de
  listas, Listas principales, el Validador de pedidos y el Maestro de apoyos.
- **Excepciones:**
  - Vacío significa «sin margen definido». Un producto «tiene margen» si tiene al menos uno de los
    cuatro. Un producto cuyo proveedor no tiene margen queda sin margen.
  - Masivo Food y Market Apartadó toman el margen Food service cuando el producto no los tiene;
    Mayoristas nunca toma otro.
  - La copia diaria del DWH no escribe márgenes, observaciones ni impuesto al licor; al terminar,
    Ajuste de márgenes recalcula los márgenes con el proveedor, el grupo y la categoría que trajo.
    Los demás datos del producto que se editen a mano (descripción, marca, categoría…) se
    sobrescriben en la siguiente copia. El estado y el proveedor comercial no se editan.
  - Cada producto guarda de dónde vino su margen («regla» desde 2026-12-17), qué regla le dio cada
    canal, quién lo cambió y cuándo.
  - El Margen Empleado JDH es aparte: solo arma la lista de precios de empleados, ningún margen
    objetivo lo lee y no cuenta para «tiene margen». Todo producto arranca en 13 %.
- **Desde:** Sin fecha registrada. El margen Salsamentarias se eliminó el 2026-11-23: esos
  clientes usan el margen Mayoristas.

## Carga masiva de márgenes {#maestros-margenes-carga-masiva}

- **Qué hace:** carga a la vez las observaciones y el impuesto al licor de muchos productos con un
  archivo .xlsx o .csv con la columna Referencia y al menos una de margen. Todo archivo se simula
  primero: se ve cuántos productos cambian, cuántos quedan igual, qué referencias no existen y qué
  filas son inválidas, con el antes y el después. Solo al aplicar se escribe. Desde 2026-12-17 las
  columnas de margen por canal se leen pero no se escriben: si alguna trae un valor distinto al
  del producto, el reporte avisa una vez que se ignoró (los márgenes salen de
  [Ajuste de márgenes](ajuste-margenes.md)).
- **Dónde aplica:** Maestros › Productos › actualizar márgenes (plantilla, simulación y carga).
- **Cálculo:**
  ```formula
  celda vacía        → el margen queda como está
  celda 0            → borra el margen (sin margen definido)
  valor menor que 1  → fracción (0,18 = 18 %)
  valor de 1 a 100   → puntos (18 o 18 % = 18 %)
  ```
- **Excepciones:**
  - Columnas reconocidas: Margen Lista 1 (también Margen Lista, Margen Food Service y Margen
    Food), Margen Mayorista o Margen Mayoristas, Margen Masivo Food y Margen Market Apartadó. Una
    columna con otro nombre se ignora entera, sin aviso; también Margen Salsamentarias.
  - Un valor fuera de 0 a 100, o con texto, invalida esa fila completa; las demás se aplican.
  - Una referencia que no está en el maestro se reporta y no se aplica. Si una referencia se
    repite, gana la última fila.
  - Observaciones se carga si viene; un 0 en Observaciones no cuenta como nota.
  - La plantilla tiene la forma del libro Maestro Margen (hoja Margen Producto y tabla IMPUESTOS),
    así que el libro del área se sube tal cual. Se descarga con los márgenes actuales o vacía.
  - Hasta 60.000 filas y 20 MB por archivo (configuración del servidor; la cambia TI). El reporte
    lista los primeros 500 cambios.
- **Ejemplo:** una fila con Margen Lista 1 = 18, Margen Mayorista vacío y Margen Masivo Food = 0
  deja Lista 1 en 18 %, no toca Mayoristas y deja el producto sin margen Masivo Food.
- **Desde:** Sin fecha registrada. La columna Margen Food se lee desde 2026-12-03: antes se
  ignoraba y los productos codificados desde 2026-11-27 quedaron sin margen Lista 1.

## Edición manual de márgenes {#maestros-margen-manual}

- **Qué hace:** corrige las observaciones, el Margen Empleado JDH y el impuesto al licor de un
  producto sin armar un archivo.
- **Dónde aplica:** Maestros › Productos › editar márgenes de un producto.
- **Excepciones:**
  - Desde 2026-12-17 los márgenes por canal no se editan a mano: salen de
    [Ajuste de márgenes](ajuste-margenes.md). Si se envían con su valor actual se ignoran; con
    otro valor se rechazan.
  - Observaciones vacías las borran.
  - Un producto que ya paga impuesto al licor debe traer los tres valores (Nacional, Costa y
    grupo impositivo). Uno que no lo pagaba puede empezar a pagarlo.
  - El Margen Empleado JDH es opcional: si no se envía, se conserva.
- **Desde:** Sin fecha registrada.

## Impuesto al licor en el maestro {#maestros-impuesto-licor}

- **Qué hace:** guarda por producto el impuesto al consumo de licor por unidad en la región
  Nacional y en la Costa, y su grupo impositivo (0503 vinos, 0509 licores).
- **Dónde aplica:** Maestros › Productos (impuesto licor y filtro «paga impuesto al licor»);
  Cotizador › impuesto licor de la línea; Validador de pedidos › impuesto al licor faltante.
- **Excepciones:**
  - En el archivo de márgenes, la tabla IMPUESTOS (Sku, Nacional, Costa, Grupo impositivo) manda
    sobre la columna IMPTOLIC de la hoja de márgenes.
  - IMPTOLIC en 0 sin fila en la tabla quita el impuesto en todas las regionales. Un grupo
    impositivo «0» lo borra.
  - Un producto paga impuesto al licor si su valor Nacional o Costa es mayor que 0.
  - El Cotizador usa el valor Costa para los clientes que facturan desde el C.O. 004; sin valor
    Costa, el Nacional.
  - El Validador de pedidos marca las líneas de estos productos que llegan sin el impuesto (ver
    [Validador de pedidos](validador-pedidos.md#validador-impuesto-licor)).
- **Desde:** Sin fecha registrada.

## Histórico de alzas {#alzas-historico}

- **Qué hace:** guarda cada cambio de costo que un proveedor notificó para una referencia:
  cuándo se notificó, cuándo rige (fecha de incremento), cuándo se cargó en SIESA, el costo
  anterior y el nuevo con y sin impuesto saludable, la variación y el estado.
- **Dónde aplica:** Maestros › Productos › Histórico de alzas; Costos › Acumulado de alzas.
- **Excepciones:**
  - Entra de dos fuentes: las alzas de proveedor aprobadas en Costos (llegan solas, notificadas y
    pendientes en SIESA) y el libro del área.
  - La descripción, el proveedor y la categoría se leen del maestro de productos, no del
    histórico. Una referencia que el maestro ya no tiene se conserva y se marca «No está en el
    maestro de productos».
  - El histórico se ordena por la última fecha de incremento primero.
- **Desde:** Sin fecha registrada. Las alzas aprobadas en Costos llegan desde 2026-11-23.

## Estado de un alza: subió, bajó o estable {#alzas-estado}

- **Qué hace:** cada fila dice si el costo subió, bajó o quedó estable.
- **Dónde aplica:** Maestros › Productos › Histórico de alzas (estado y conteos); análisis y
  comunicado de alzas.
- **Cálculo:**
  ```formula
  estado = el «Estado Incremento» del libro; si viene vacío:
    subió   si costo nuevo > costo anterior
    bajó    si costo nuevo < costo anterior
    estable si son iguales
  variación $ = costo nuevo − costo anterior   (si el libro no la trae)
  ```
- **Excepciones:**
  - En esa comparación los costos van con impuesto saludable cuando la fila lo trae, y sin él si
    no.
  - Sin los dos costos y sin estado en el libro, la fila queda sin estado.
  - El análisis y el comunicado, cuando la fila no tiene estado, lo deducen de los costos sin
    impuesto saludable, y si faltan, de la Variación % del libro.
- **Desde:** Sin fecha registrada.

## Alza pendiente en SIESA {#alzas-pendiente-siesa}

- **Qué hace:** un alza sin fecha de cargue en SIESA está pendiente. Si es el alza más reciente de
  la referencia, el Cotizador compara su costo nuevo con la cotización del proveedor y el
  inventario, y toma el mayor (ver [Costos y márgenes](costos-y-margenes.md#costo-efectivo)).
- **Dónde aplica:** Maestros › Productos › Histórico de alzas (filtro y conteo de pendientes,
  marcar como cargadas); Cotizador, Actualización de listas, Listas principales y Maestro de
  apoyos › costo efectivo.
- **Cálculo:**
  ```formula
  alza más reciente = la de fecha de incremento más reciente; en empate, la última notificada
  costo que compara = costo nuevo con impuesto saludable (sin él si la fila no lo trae), si es mayor que 0
  ```
- **Excepciones:**
  - Si el alza más reciente ya tiene fecha de SIESA, la referencia no compara nada extra, aunque
    una más vieja haya quedado sin fecha.
  - Una alza deja de estar pendiente al confirmar su lote de cargue o al marcarla como cargada.
  - Marcar como cargadas: las elegidas o todas las pendientes del filtro, hasta 2.000, con una
    fecha de hoy o anterior; se marcan también «Cambio en SIESA». Las que ya tienen fecha o
    están en un lote abierto quedan por fuera.
  - Fila por fila la fecha se puede poner o quitar (quitarla la deja pendiente otra vez). No se
    aceptan fechas anteriores al año 2000.
- **Desde:** Sin fecha registrada. Marcar como cargadas sin lote rige desde 2026-11-25.

## Carga y exportación del libro de alzas {#alzas-carga-libro}

- **Qué hace:** exporta el histórico con las 29 columnas del libro del área, que lo edita en su
  hoja y lo vuelve a subir. La carga se simula primero y solo al aplicar escribe filas nuevas o
  cambiadas.
- **Dónde aplica:** Maestros › Productos › Histórico de alzas (exportar y cargar libro).
- **Cálculo:**
  ```formula
  llave de una fila = referencia + fecha de incremento + fecha de notificación + regional (si no es NACIONAL)
  ```
- **Excepciones:**
  - Varias filas con la misma llave son alzas encadenadas el mismo día: cada una se guarda en su
    orden. Solo una fila idéntica, valor por valor, cuenta una vez.
  - Una fila que vino de una alza aprobada en Costos conserva su origen: el libro cambia sus
    valores, nunca de dónde vino.
  - El libro se lee como lo lleva el área: montos como texto, errores de fórmula y guiones como
    vacíos, y palabras donde va un costo como observación. Solo un número ilegible se
    reporta, con su fila.
  - Las columnas del producto (proveedor, descripción, empaque, estado, categoría…) no se cargan:
    mandan las del maestro.
  - El reporte dice filas leídas, nuevas, que cambian, sin cambios, repetidas, referencias fuera
    del maestro y pendientes en SIESA. Hasta 200.000 filas y 20 MB.
- **Desde:** 2026-11-25. La llave con regional y las alzas encadenadas rigen desde 2026-11-24.

## Análisis de alzas {#alzas-analisis}

- **Qué hace:** responde, por referencia, cuánto subió en un período, cada cuánto sube y cómo
  terminó su último cambio. Compara costos, no encadena variaciones, porque el libro está
  digitado a mano y sus filas no forman una cadena limpia.
- **Dónde aplica:** Maestros › Productos › Análisis de alzas; Costos › Acumulado de alzas.
- **Cálculo:**
  ```formula
  costo inicial = costo nuevo de la última alza antes del período; si no hay, costo anterior de la primera del período
  costo final   = costo nuevo de la última alza del período
  cambio en el período = costo final / costo inicial − 1
  movimiento = subió si cambio > 0,005 puntos; bajó si cambio < −0,005 puntos; si no, estable
  cada cuánto = mediana de días entre alzas (estado subió) consecutivas del período
  alza típica = mediana de la variación de las alzas del período
  ```
- **Excepciones:**
  - Las filas se fechan por la fecha de incremento, no por la de notificación. Las posteriores al
    período no cuentan; las anteriores solo dan el costo inicial.
  - Los costos van sin impuesto saludable; con él solo si a la fila le falta el otro. Un costo de
    1 peso o menos es un marcador y no cuenta.
  - Períodos: último mes, último año (por defecto), 2 años, todo el histórico, un mes o un rango
    de días. Los predefinidos van desde el mismo día de hace 1, 12 o 24 meses hasta la última
    alza, aunque rija después de hoy.
  - «Cada cuánto» necesita dos alzas en el período. La variación de una fila es su costo nuevo
    contra su costo anterior; sin ese par, la Variación % del libro.
  - Una referencia está pendiente si la última alza de su período no tiene fecha de SIESA.
  - Filtro por C.O. o instalación: solo las referencias activas en una bodega activa de ese C.O.
    o esa instalación, y de cada una sus filas nacionales y las de la regional de ese C.O.
    (ANTIOQUIA 001, PEREIRA 002, BOGOTA 003, CARTAGENA 004, BUCARAMANGA 005, BARRANQUILLA 009). Un
    C.O. sin regional (Urabá, Valledupar…) ve solo las nacionales. Si el DWH no responde, el
    análisis con ese filtro no se muestra.
- **Ejemplo:** una referencia que antes del período costaba 10.000 y cuyo último costo del
  período es 10.650 subió 6,5 %, aunque en el medio haya una fila mal digitada.
- **Desde:** Sin fecha registrada. Los filtros por C.O. e instalación rigen desde 2026-11-24.

## Comunicado de alzas {#alzas-comunicado}

- **Qué hace:** desde el análisis, arma el «Comunicado Alza de precios proveedor» de las
  referencias elegidas (una a una o todas las del filtro, hasta 2.000): de cada referencia, su
  alza más reciente del período, una fila por regional.
- **Dónde aplica:** Maestros › Productos › Análisis de alzas › comunicado.
- **Cálculo:**
  ```formula
  Precio Nuevo = el precio Lista 1 que guarda la fila; si no lo tiene:
    costo nuevo / (1 − margen)
  con «sumar incremento»: costo nuevo × (1 + incremento de costo Generales) / (1 − margen), siempre
  margen = el de la fila si es una fracción válida; si no, el margen Lista 1 del maestro de productos
  ```
- **Excepciones:**
  - Cuentan las alzas de cualquier origen (libro o Costos). Una referencia con costo nacional y
    otro para Antioquia lleva las dos filas.
  - El costo nuevo va con impuesto saludable cuando la fila lo trae. El precio se redondea al
    centavo.
  - Estado SIESA: «Cargada en SIESA» o «Pendiente de cargue». Análisis: SUBIO, BAJO o ESTABLE.
  - Si las referencias elegidas no tienen alzas en el período, no se genera.
  - Lo genera quien ve el análisis.
- **Parámetro:** incremento de costo de las listas Generales:
  {{parametro:incremento_costo_generales}} (Ajuste de criterios), solo con «sumar incremento».
- **Ejemplo:** costo nuevo 10.000 y margen Lista 1 de 20 %: Precio Nuevo 12.500,00. Sumando un
  incremento de 0,4 %: 10.040 / 0,80 = 12.550,00.
- **Desde:** 2026-12-09. Decisión de BI: muchas alzas no llegan en la MAESTRA del proveedor, así
  que el análisis también genera el comunicado.

## Cambios de precio para Comercial {#alzas-cambios-precio}

- **Qué hace:** muestra a los directores y coordinadores de Comercial las alzas del histórico sin
  ningún costo: de cada fila, la variación %, si subió, bajó o quedó estable, y el precio óptimo
  sugerido de cada canal. Se filtra por referencia o descripción, proveedor, categoría, mes de
  la fecha de incremento, estado, pendientes de SIESA y, desde el 2026-12-21, por regional y
  bodegas, con el mismo filtro del cotizador: uno o varios C.O. (cada uno con su regional) y,
  dentro de cada uno, sus bodegas principales, de solicitudes puntuales o promocionales.
- **Dónde aplica:** Maestros › Productos › Cambios de precio (permiso Productos: cambios de
  precio, solo lectura).
- **Cálculo:**
  ```formula
  variación % = costo nuevo / costo anterior − 1 (en la misma base); si no se puede, la Variación % de la fila
  estado = el de la fila; si no tiene, el signo de la variación
  precio óptimo = ⌈ costo nuevo × (1 + incremento) / (1 − margen del canal) ⌉, al peso hacia arriba
  Food Service = margen Lista 1 e incremento de las listas Generales
  Masivo Food = margen Masivo Food e incremento de las listas Generales
  Mayoristas = margen Mayoristas e incremento de las listas Mayoristas
  ```
- **Excepciones:**
  - El costo nuevo va con impuesto saludable cuando la fila lo trae, como el comunicado de
    Costos. La vista nunca muestra el costo anterior, el nuevo ni la variación en pesos.
  - Sin costo nuevo, o sin el margen del canal en el maestro de productos, ese precio queda en
    blanco.
  - El filtro de estado y los conteos usan el estado guardado de la fila, como el histórico.
  - Con regional y bodegas quedan las referencias activas en esas bodegas, con sus alzas
    nacionales y las de la regional de esos C.O. Un C.O. sin grupos marcados cuenta todas sus
    bodegas activas.
- **Parámetro:** incremento de costo de las listas Generales:
  {{parametro:incremento_costo_generales}}; de las listas Mayoristas:
  {{parametro:incremento_costo_mayoristas}} (Ajuste de criterios).
- **Ejemplo:** costo nuevo 1.000, margen Lista 1 de 20 % e incremento de 0,4 %: 1.004 / 0,80 =
  1.255 en Food Service.
- **Desde:** 2026-12-15. Decisión del 2026-12-15: Comercial deja de ver los costos de las alzas y
  ve solo la variación y los precios sugeridos.

## Lotes de cargue a SIESA {#alzas-lotes-siesa}

- **Qué hace:** lleva alzas pendientes a SIESA como cotización de proveedor (plano de Impodatos
  0212 y su libro IncrementoCostos Entradas). Se eligen las alzas en el histórico o las
  referencias en el análisis, se revisa qué va y qué queda por fuera, y se genera el lote. Tras
  cargar el plano en SIESA, el lote se confirma; si no se cargó, se anula y las alzas quedan
  libres.
- **Dónde aplica:** Maestros › Productos › Histórico de alzas y Análisis de alzas (generar lote);
  Maestros › Productos › Lotes de cargue (descargar, confirmar y anular); Costos › Acumulado de
  alzas.
- **Cálculo:**
  ```formula
  precio = costo nuevo sin impuesto saludable
  fecha de activación = la más tardía entre la fecha de incremento y el día en que se genera el lote
  fecha final = 2099-12-31
  proveedor, sucursal, unidad y días de entrega = los de la cotización vigente más reciente de la referencia en su unidad de inventario
  ```
- **Excepciones:**
  - Quedan por fuera, con el motivo: un alza ya cargada en SIESA, en otro lote sin confirmar, de
    una regional (la cotización de SIESA es de toda la compañía), sin costo nuevo sin impuesto
    saludable, sin fecha de incremento, una más vieja de una referencia que va dos veces (va la
    más reciente) o de una referencia sin cotización vigente en su unidad de inventario (la
    primera se crea a mano en SIESA).
  - Si la referencia tiene cotización vigente de varios proveedores, va la del más reciente y el
    lote muestra los otros NIT.
  - Un lote lleva hasta 2.000 alzas, y un alza está en un solo lote abierto a la vez.
  - Confirmar pone a las alzas del lote la fecha de cargue (hoy o anterior) y la marca «Cambio en
    SIESA»: dejan de estar pendientes y el Cotizador deja de compararlas.
  - Los archivos se vuelven a escribir desde lo guardado: una segunda descarga es idéntica.
  - Generar, confirmar y anular es para quien gestiona el histórico; ver los lotes, para quien
    tiene Productos: lotes de cargue.
- **Desde:** 2026-11-25. Decisión del 2026-11-25: la fecha de activación nunca va hacia atrás y
  las alzas de una regional no se cargan. El lote desde el análisis rige desde 2026-12-09.

## Actualización a pedido de los maestros {#maestros-actualizacion-a-pedido}

- **Qué hace:** pide al DWH que recargue desde el ERP el maestro de Clientes (unos 15 minutos) o
  el de Productos (unos 6 minutos), sin esperar la carga programada. Al terminar avisa en la
  campana a quien la lanzó y vuelve a copiar ese maestro en la plataforma.
- **Dónde aplica:** Maestros › Actualización de maestros.
- **Excepciones:**
  - Quien tiene lectura ve el panel; solo quien gestiona lanza una actualización. Está encendida
    por defecto en BI. No hay horarios: solo es manual.
  - Mientras recarga, el DWH sigue sirviendo los datos anteriores hasta que los nuevos están
    listos.
  - Productos espera a Clientes: comparten un turno de transformación en el DWH. Si se piden
    juntos, o Clientes está corriendo, Productos queda «esperando» y se lanza cuando Clientes
    termina.
  - Un maestro con una actualización en curso no se lanza dos veces: se informa «Ya hay una
    actualización en curso» y se sigue esa corrida.
  - Lanzada en las horas de carga programada del DWH (06:35, 07:30 a 09:30, 09:35, 13:35 y 15:35)
    queda en cola detrás de ellas. El panel avisa, pero no lo impide.
  - Cuenta como fallida si el DWH la reporta fallida, no responde o pasan 3 horas sin terminar
    (configuración del servidor; la cambia TI).
  - Productos no trae precios de lista.
- **Desde:** 2026-12-07.

## Actualizar productos desde el DWH {#maestros-actualizar-productos}

- **Qué hace:** copia a la plataforma los productos y los proveedores comerciales que el DWH tiene en
  ese momento, sin esperar la tarea diaria. Corre en segundo plano y recalcula los márgenes de los
  productos que cambiaron.
- **Dónde aplica:** Maestros › Productos › botón «Actualizar productos».
- **Excepciones:**
  - Lo usa quien gestiona los maestros. Los demás ven cuándo fue la última actualización.
  - No consulta SIESA. Un producto recién creado en el ERP llega con la carga del DWH o con la
    [actualización a pedido](maestros.md#maestros-actualizacion-a-pedido), que recarga el DWH y luego
    hace esta misma copia.
  - Un producto que el DWH ya no trae queda inactivo; no se borra.
  - No trae el costo promedio, que tiene su propia tarea.
  - Con una actualización en curso no se lanza otra.
- **Desde:** 2026-12-22.
