---
titulo: Validador de pedidos
resumen: Cuándo un pedido retenido por SIESA se libera o queda retenido, y cómo se recompone su margen con los apoyos de los proveedores.
modulos: [validador-pedidos]
orden: 70
---

El validador lee el reporte de pedidos retenidos de SIESA y decide, línea por línea y pedido por
pedido, cuáles quedan **listos para liberación** y cuáles quedan **pendientes de validación**, con
el motivo. Cada regla dice su efecto: **libera**, **retiene**, **alerta** (avisa y frena la
liberación automática) o **informa** (solo muestra un dato).

## Lectura del archivo de pedidos retenidos {#validador-lectura-archivo}

- **Qué hace:** lee el reporte de SIESA y convierte cada fila en una línea de pedido. Efecto:
  informa.
- **Dónde aplica:** Validador de pedidos › subir archivo y revalidar.
- **Cálculo:**
  ```formula
  margen de la línea = Margen promedio del reporte / 100      (2,2212 = 2,22 %)
  descuento de la línea = Descuento promedio del reporte / 100  (15 = 15 %)
  ```
- **Excepciones:**
  - Acepta Excel (.xlsx, .xlsm) y CSV. Un .xls se guarda antes como .xlsx.
  - Las columnas se buscan por su encabezado, en cualquier orden, y el encabezado puede estar
    debajo de un título (dentro de las primeras 15 filas). Si el libro tiene varias hojas, se usa
    la primera que trae el encabezado.
  - Columnas obligatorias: Nro documento (el pedido), Cliente factura (NIT), Referencia, Precio
    unit., Margen promedio y PROVEEDOR. Del proveedor se toma el código comercial: «359 - LOCERIA
    COLOMBIANA S.A.» es el 359.
  - Columnas opcionales: Fecha (define la vigencia de los apoyos; sin fecha se usa el día de la
    validación), Vlr. imp. IMPTOLIC (impuesto al licor que trae la línea), Descuento promedio
    (también Descuento, Dcto promedio o Porcentaje descuento) y Bodega (de ella salen el costo
    promedio y las existencias).
  - Una celda ilegible no descarta la fila: el valor queda vacío y la línea sale pendiente por
    datos incompletos.
  - Al validar se lee el inventario de SIESA del día. Si no responde, el archivo no se valida,
    porque sin el costo de la bodega las reglas de margen 100 % y precio libre decidirían mal.
- **Parámetro:** tamaño máximo de 10 MB y 10.000 líneas por archivo (configuración del servidor;
  los cambia TI).
- **Desde:** Sin fecha registrada. Las columnas Descuento promedio y Bodega se leen desde
  2026-11-27.

## Datos incompletos en el archivo {#validador-datos-incompletos}

- **Qué hace:** deja pendiente la línea a la que le falta el proveedor, el precio o el margen.
  Efecto: retiene.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (motivo «Datos incompletos en el
  archivo»).
- **Excepciones:** el margen del pedido no rescata un pedido con una línea así; solo lo libera
  una persona.
- **Desde:** Sin fecha registrada.

## Margen de referencia de la línea {#validador-margen-referencia}

- **Qué hace:** elige el margen óptimo del producto contra el que se compara cada línea: el de la
  lista de unidad de negocio del cliente (Food service, Mayoristas, Masivo Food o Market
  Apartadó). Cómo se elige esa lista está en [Costos y márgenes](costos-y-margenes.md). Efecto:
  informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (el margen con el que se comparó
  cada línea).
- **Excepciones:**
  - Si la línea del archivo trae CANAL, ese canal decide entre Food service y Mayoristas, por
    encima del canal mayoritario del cliente en el maestro.
  - Un cliente de un vendedor del equipo MASIVO FOOD cuya línea viene por el canal Mayoristas y
    Distribuidores o Subdistribuidor usa el margen Mayoristas. Salsamentarias no entra en esta
    regla y conserva el margen Masivo Food.
  - Un cliente que no está en el maestro se decide solo por el canal del archivo: Mayoristas y
    Distribuidores, Subdistribuidor y Salsamentarias usan el margen Mayoristas; cualquier otro
    canal, el de Food service.
  - Masivo Food y Market Apartadó caen en el margen Food service cuando el producto no tiene ese
    margen. Mayoristas nunca cae en otro.
  - Un producto sin margen para esa lista no se puede comparar, y el detalle lo dice.
- **Desde:** Sin fecha registrada. El margen Mayoristas para las sucursales mayoristas de clientes
  Masivo Food rige desde 2026-12-14.

## Qué apoyos aplican a una línea {#validador-apoyos-aplicables}

- **Qué hace:** escoge del maestro de apoyos los que cubren la línea en la fecha del pedido.
  Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (todos los apoyos evaluados, con su
  resultado).
- **Excepciones:**
  - Cuentan los apoyos del mismo proveedor comercial, más los que no tienen proveedor pero son de
    la misma referencia. Solo los tipos Apoyo táctico, Actividad descuento temporal y Excepción
    margen JDH; no los anulados ni los desactivados.
  - Deben estar vigentes en la fecha del pedido. Un apoyo que cubriría la línea en otra fecha la
    deja pendiente como «Apoyo fuera de vigencia».
  - Las actividades temporales se miden contra el día en que se valida el archivo, no contra la
    fecha del pedido. Al revalidar se vuelven a leer, así que un pedido validado el último día de
    la actividad y revalidado al día siguiente ya no la toma.
  - Alcance: cliente, referencia y bodega deben ser iguales; canal, regional y unidad de negocio
    se comparan con los del archivo y los del cliente en el maestro. Un campo vacío en el apoyo
    significa «todos». «RESTAURANTE» cubre «RESTAURANTES».
  - Con el cliente desconocido, un apoyo restringido por regional o unidad de negocio no aplica.
  - Una línea de una bodega promocional solo toma los apoyos que dicen cubrir bodegas
    promocionales.
  - Jerarquía de cliente: el apoyo del NIT deja fuera al del grupo empresarial. El archivo no trae
    la sucursal, así que un apoyo de NIT-sucursal no aplica. Los apoyos sin cliente (por canal,
    regional…) se evalúan todos.
  - El apoyo de un grupo empresarial cubre a todos los clientes del grupo, también a los que
    entraron después de cargarlo.
  - Las condiciones especiales del libro de apoyos no se aplican: siguen documentadas, pero
    algunas no se pueden automatizar.
- **Desde:** Sin fecha registrada. El apoyo por grupo empresarial rige desde 2026-11-20 y la
  jerarquía NIT-sucursal, NIT y grupo desde 2026-11-24.

## Margen objetivo de un apoyo {#validador-margen-objetivo-apoyo}

- **Qué hace:** fija el margen que la línea debe alcanzar con el apoyo para cumplirlo. Efecto:
  informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (margen objetivo de cada apoyo).
- **Cálculo:**
  ```formula
  margen objetivo = el primero que exista de:
    mínimo autorizado JDH del apoyo
    margen pactado del apoyo (en un % Margen Garantizado, el margen garantizado)
    margen mínimo del apoyo
    margen lista del apoyo
    margen de referencia de la línea
  ```
- **Excepciones:**
  - Sin ninguno de esos márgenes, el apoyo no es evaluable.
  - Si el apoyo pide una cantidad mínima y el pedido trae menos, no cumple.
  - En un % Margen Garantizado el objetivo es su margen garantizado. La línea lo alcanza si se
    vendió al mínimo del proveedor o por encima; vendida por debajo, no lo alcanza (ver
    [Apoyo completo de la línea](validador-pedidos.md#validador-apoyo-completo)).
  - Excepción de margen mínimo: se cumple si el margen de la línea, sin apoyo, alcanza el mínimo
    autorizado.
  - Precio mínimo autorizado: se cumple si el margen de la línea alcanza 1 − costo ÷ precio
    autorizado, con el costo del DWH del apoyo; es lo mismo que venderla a ese precio o más. Sin
    ese costo no es evaluable (ver
    [Apoyos de proveedores](apoyos-proveedores.md#apoyo-precio-minimo-autorizado)).
  - Excepción de margen por categoría del cliente: es el mínimo de la línea aunque otro apoyo la
    decida; la línea cumple si su margen, con el dinero de ese apoyo, lo alcanza (ver
    [Apoyos de proveedores](apoyos-proveedores.md#apoyo-excepcion-margen-categoria)).
  - Puntos de margen: se cumple si el margen de la línea alcanza el margen lista menos los puntos
    pactados.
  - Rebate sobre ventas: no es evaluable por pedido, porque se liquida por periodo.
- **Desde:** Sin fecha registrada. El margen garantizado como objetivo del % Margen Garantizado
  rige desde 2026-11-18 (decisión de BI); la excepción por categoría y el Precio mínimo
  autorizado, desde el 2026-12-16.

## Apoyo completo de la línea {#validador-apoyo-completo}

- **Qué hace:** convierte el apoyo en puntos de margen sobre el precio de la línea. Un apoyo en
  pesos cuenta con los pesos que pactó el proveedor; uno en porcentaje, como proporción del
  costo. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (margen con apoyo de cada apoyo
  evaluado).
- **Cálculo:**
  ```formula
  precio del pedido = precio × (1 − descuento)
  costo de la línea = precio del pedido × (1 − margen de la línea)
  $ Costo Apoyado:
    margen con apoyo = 1 − costo apoyado / precio del pedido
  $ Apoyo en Costo y $ Apoyo en Precio Lista:
    margen con apoyo = margen de la línea + $ apoyo por unidad / precio del pedido
  apoyos en %:
    apoyo completo (puntos sobre el precio) = (apoyo / costo) × (1 − margen de la línea)
  ```
- **Excepciones:**
  - Un apoyo en pesos no depende del costo DWH, que trae el incremento de costo de la familia y el
    del pedido no. Si el pedido viene en otra unidad que el apoyo (caja contra unidad: un costo es
    más de 1,4 veces el otro), los pesos no son comparables y se usa la proporción apoyo / costo
    DWH, como en los apoyos en %.
  - Los apoyos en % se calculan con el costo DWH del apoyo, el mismo del cotizador. Sin él, valen
    el costo y el precio de lista guardados en el apoyo, también para los apoyos en pesos. Cómo
    vale cada tipo de apoyo está en [Apoyos de proveedores](apoyos-proveedores.md).
  - El margen puede diferir del margen recompuesto del maestro de apoyos: el maestro lo mide al
    precio apoyado y el validador, al precio del pedido.
  - % Margen Garantizado: paga la proporción fija (margen garantizado − mínimo del proveedor) /
    (1 − mínimo del proveedor) del costo. Si el apoyo no trae su propio mínimo, usa el mínimo
    apoyado por proveedor de Ajuste de criterios. Una línea vendida por debajo de ese mínimo queda
    por debajo del margen garantizado.
- **Parámetro:** Mínimo apoyado por proveedor: {{parametro:minimo_apoyado_proveedor}} (Ajuste de
  criterios).
- **Ejemplo:**
  - Línea al 10 % de margen con un apoyo del 10 % sobre el costo: el apoyo completo es
    0,10 × 0,90 = 9 puntos.
  - PV-00004043, referencia 1419 (Familia): costo apoyado de $237.418 por caja de 6, $39.569,67
    por unidad, vendido a $47.674: 1 − 39.569,67 / 47.674 = 17,00 %.
- **Desde:** Sin fecha registrada. El mínimo del proveedor en el % Margen Garantizado rige desde
  2026-11-23, y el mínimo general de Ajuste de criterios desde 2026-12-10. Los apoyos en pesos
  cuentan con sus pesos desde 2026-12-22, decisión de BI (antes se llevaban a una proporción del
  costo DWH y el ejemplo de la 1419 daba 17,33 %).

## Recomposición del margen según cómo liquida el proveedor {#validador-recomposicion-liquidacion}

- **Qué hace:** suma al margen de la línea la parte del apoyo que el proveedor reconoce, según
  cómo liquida sus apoyos. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › vista general (columna «Margen recompuesto PV») y
  detalle del pedido (margen con apoyo de cada línea).
- **Cálculo:**
  ```formula
  precio del pedido  = precio × (1 − descuento)   (venga el descuento en su campo o en el precio)
  precio lista       = costo / (1 − margen óptimo del producto para el cliente)
  precio negociado   = precio lista − $ apoyo   (el precio apoyado sugerido)
  apoyos en % (sobre el costo o el precio lista):
    no trasladado    = máx(0, precio del pedido − precio negociado) / precio lista
    % reconocido     = máx(0, % del apoyo − no trasladado)
  apoyos en valor (por unidad, costo neto, precio neto):
    vendido por encima del precio negociado → el apoyo se pierde; si no, cuenta completo
  margen recompuesto = margen de la línea + apoyo reconocido
  ```
- **Excepciones:**
  - Proveedores que liquidan completo ({{proveedores_liquidacion_completa}}): se reconoce el
    apoyo completo, sea cual sea el precio al que se vendió.
  - Los demás proveedores: solo cuenta lo que le llegó al cliente. Es la misma regla de la
    [Liquidación de apoyos](liquidacion-apoyos.md), así que lo que el validador reconoce es lo
    que después se le cobra al proveedor.
  - Un % Margen Garantizado cuenta completo: el proveedor garantiza su margen a cualquier precio.
  - En los apoyos en valor, el precio negociado se calcula con el costo DWH del apoyo: es el mismo
    precio apoyado sugerido que muestra el maestro de apoyos (desde 2026-12-22).
  - El mínimo autorizado JDH del apoyo no cambia el precio negociado: es el piso de margen que la
    línea debe alcanzar con el apoyo. Entre el precio apoyado mínimo y el sugerido el apoyo cuenta
    completo.
  - Sin precio negociado (el producto no tiene margen óptimo para el cliente), el apoyo cuenta
    completo.
  - Un apoyo que se pierde sale como «Apoyo sin efecto» y la línea se decide por su margen.
  - Las actividades temporales tienen su propia regla:
    [Actividades temporales](validador-pedidos.md#validador-actividades-temporales).
- **Parámetro:** proveedores que liquidan el apoyo completo, en Ajuste de criterios.
- **Ejemplo:**
  - Apoyo del 30 % sobre el precio lista, y al cliente le llegó el 28 %: el proveedor reconoce
    el 28 %.
  - Apoyo en valor con precio negociado de $14.800, vendido a $15.000: el apoyo de ese ítem se
    pierde.
  - PV-02633539, referencia 13953 (McCain): 24 % sobre el costo de $30.031 con mínimo autorizado
    de 16,91 %. Vendido a $27.467 sin descuento, por debajo del precio negociado, cuenta
    completo y la línea queda en 16,91 %.
  - PV-02635475, referencia 15118 (Diversey): $9.654,61 por unidad sobre el precio lista, costo
    $47.812,49, Food Service 18 % y mínimo JDH 17 %. Precio lista $58.307,91, precio negociado
    $48.653,30 y precio apoyado mínimo $45.973,35. Vendido a $48.421, el apoyo cuenta completo y
    la línea queda en ≈21,6 %.
- **Desde:** 2026-12-14 para los proveedores que liquidan completo. Desde 2026-12-15, decisión de
  BI: los demás proveedores se validan por precio y no por el campo de descuento. Desde
  2026-12-17, decisión de BI: el precio negociado es el sugerido también con mínimo JDH (antes
  era el precio apoyado mínimo y la línea solo pasaba vendida exactamente a ese precio).

## Actividades temporales {#validador-actividades-temporales}

- **Qué hace:** una Actividad descuento temporal solo cuenta con el descuento de pie de factura
  de SIESA que trae la línea, desde 0 hasta el valor de la actividad. Se aplica a todos los
  proveedores, también a los que liquidan completo. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (margen con apoyo y detalle «actividad
  temporal»).
- **Cálculo:**
  ```formula
  apoyo reconocido = mín(valor de la actividad, descuento de la línea / (1 − descuento de la línea))
  ```
- **Excepciones:**
  - Sin descuento en la línea la actividad no aporta: sale como «Apoyo sin efecto: el pedido no
    trae el descuento de la actividad temporal» y nunca libera la línea.
  - El tope del margen óptimo solo se aplica a los proveedores que no liquidan completo.
- **Ejemplo:** proveedor que liquida completo, línea al 10 % con una actividad de 9 puntos. Con
  3 % de descuento en la línea suma 3,09 puntos (margen 13,09 %); sin descuento queda en 10 %.
- **Desde:** 2026-12-14. Decisión de BI: SIESA lleva estas actividades como descuento a pie de
  factura, y así se distinguen.

## Retenido por descuento mal montado {#validador-descuento-mal-montado}

- **Qué hace:** si la línea trae descuento y la referencia tiene una actividad temporal en el
  maestro que todavía no empieza el día en que se valida el archivo (y ninguna vigente), la línea
  queda pendiente con «Retenido por descuento mal montado». Efecto: retiene.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (motivo de la línea y chip «Descuento
  mal montado» junto al descuento).
- **Cálculo:**
  ```formula
  retiene si: descuento de la línea > 0
              y la referencia tiene actividades temporales que cubren la línea y aún no empiezan
              y ninguna está vigente el día de la validación
  ```
- **Excepciones:**
  - El detalle dice desde cuándo rige la próxima actividad de la referencia.
  - Retiene aunque otro apoyo (por ejemplo, un táctico del cliente) haga cumplir la línea. Ningún
    apoyo recompone la línea: cuenta con el margen del archivo.
  - El margen del pedido no la rescata, ni con umbral ni con tolerancia. Solo una persona puede
    liberar el pedido, con aprobación manual.
  - Una actividad que ya terminó no retiene: ver
    [Actividad temporal vencida](validador-pedidos.md#validador-actividad-vencida).
- **Ejemplo:** la actividad de Unilever sobre la referencia 1001 rige del 20/12/2026 al
  31/12/2026. Un pedido con 10 % de descuento validado el 15 queda retenido.
- **Desde:** 2026-12-15. Decisión de BI. Desde el 2026-12-21 solo retiene una actividad que aún no
  empieza.

## Actividad temporal vencida {#validador-actividad-vencida}

- **Qué hace:** si la actividad temporal de la referencia terminó antes del día en que se valida
  el archivo, la referencia se trata como un producto normal: la actividad no se mira, ni como
  apoyo fuera de vigencia ni para retener el descuento. Si la línea trae descuento es porque el
  cliente lo tiene; la línea se decide con su margen (y sus otros apoyos) y el descuento se
  resalta con la chip «Actividad vencida». Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (chip «Actividad vencida» junto al
  descuento).
- **Excepciones:**
  - Si otra actividad de la referencia está vigente, cuenta esa; si otra todavía no empieza, la
    línea con descuento queda retenida por descuento mal montado.
  - Sin descuento en la línea no se resalta nada.
  - Los archivos validados antes del 2026-12-21 muestran la chip después de revalidarlos.
- **Ejemplo:** la actividad de Unilever sobre la referencia 1001 rigió del 03/12/2026 al
  14/12/2026. Un pedido del 14 con 10 % de descuento y margen 20 %, validado el 15, sale listo
  contra el margen óptimo de 19 %, con la chip «Actividad vencida».
- **Desde:** 2026-12-21. Decisión de BI: un pedido no se retiene por una actividad que ya venció.

## Descuento al cliente {#validador-descuento-cliente}

- **Qué hace:** si la línea trae descuento y la referencia no tiene actividades temporales en el
  maestro, el descuento se le dio al cliente. No se recompone con ningún apoyo de actividad, y la
  línea se decide con su margen. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (chip «Descuento al cliente» junto al
  descuento).
- **Excepciones:**
  - El margen del archivo ya viene después del descuento: SIESA margina sobre el precio neto. Así
    que no se vuelve a descontar.
  - Si un descuento sale de una actividad temporal vigente, la chip dice «Actividad temporal»; si
    la actividad ya venció, «Actividad vencida».
- **Ejemplo:** referencia a $74.924 con 10 % de descuento y costo de $60.433: el precio neto es
  $67.431 y el margen del archivo, 10,38 %. Sin el descuento sería 19,34 %.
- **Desde:** 2026-12-15. Decisión de BI.

## Apoyo sin efecto {#validador-apoyo-sin-efecto}

- **Qué hace:** un apoyo que en la línea aporta $0 se evalúa y se muestra, pero nunca es el
  motivo de liberación. La línea se decide por su propio margen. Efecto: retiene si la línea no
  alcanza su margen; si lo alcanza, libera por su margen, no por el apoyo.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (detalle «Apoyo sin efecto»).
- **Excepciones:**
  - Es sin efecto un costo apoyado por encima del costo de hoy, un apoyo con valor 0, una
    actividad temporal cuando la línea no trae descuento, o un apoyo de un proveedor que no
    liquida completo cuando el ítem se vendió por encima del precio negociado.
  - Un % Margen Garantizado que no paga nada (su margen garantizado no supera el mínimo del
    proveedor) no es sin efecto: la línea se compara igual contra el margen garantizado.
- **Desde:** 2026-11-18. Decisión de BI. El caso de la actividad sin descuento rige desde
  2026-12-14 y el del precio negociado desde 2026-12-15.

## Producto con margen 100 % {#validador-margen-100}

- **Qué hace:** una línea con margen 100 % (o más) no trae costo. Con existencias en la bodega
  del pedido queda lista para liberación; sin existencias queda pendiente con «Margen 100 %,
  revisar», y el pedido solo se libera con aprobación manual. Efecto: libera con existencias;
  retiene y alerta sin ellas.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (motivo y alerta «Margen 100 %,
  revisar»).
- **Excepciones:**
  - Esta línea no cuenta en el margen del pedido, tenga o no existencias: lo inflaría.
  - Sin existencias, el pedido no se libera ni por sus líneas ni por su margen.
  - La existencia manda sobre el costo: una línea al 100 % con costo 0 y sin existencias queda
    retenida y no pasa a precio libre.
  - Basta con existencias mayores que 0 en la bodega; no se pide que alcancen para la cantidad
    pedida.
  - Archivos validados antes de 2026-11-27 no tienen existencias leídas: se tratan como sin
    existencias hasta revalidarlos.
- **Desde:** 2026-11-27 para la liberación con existencias. La retención sin existencias no tiene
  fecha registrada.

## Costo 0 o 1: precio libre {#validador-precio-libre}

- **Qué hace:** si el costo promedio de la referencia en la bodega del pedido está entre 0 y 1
  peso (SIESA pone esos valores cuando no hay costo), no se valida el precio de venta: la línea
  queda lista con cualquier precio. Efecto: libera.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (motivo «Costo 0 o 1: precio
  libre»).
- **Excepciones:**
  - La línea no cuenta en el margen del pedido, porque lo inflaría.
  - Un costo desconocido (la referencia no está en esa bodega) no es precio libre.
  - Si al producto le falta el impuesto al licor, la línea sigue retenida.
- **Desde:** 2026-11-27.

## Impuesto al licor faltante {#validador-impuesto-licor}

- **Qué hace:** un producto con impuesto al consumo de licor en el maestro debe traerlo en la
  línea (columna Vlr. imp. IMPTOLIC). Si falta, la línea queda pendiente con «Falta el impuesto
  al licor» aunque cumpla el margen o el apoyo, y el pedido no se libera por su margen. Efecto:
  retiene y alerta.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (motivo y alerta «Falta el impuesto
  al licor», con el valor por unidad que debería traer).
- **Excepciones:**
  - Falta cuando la columna llega vacía o en 0, o cuando el archivo no la trae (formato anterior).
  - Una línea que ya estaba pendiente por otra razón conserva su motivo, pero sigue marcada y
    sigue frenando el pedido.
  - Si la línea trae el impuesto, o el producto no lo tiene, no hay marca.
  - Solo una persona puede liberar el pedido, con aprobación manual.
- **Desde:** Sin fecha registrada.

## Decisión de cada línea {#validador-decision-linea}

- **Qué hace:** decide si la línea queda lista para liberación o pendiente, con un motivo. Las
  reglas se aplican en este orden y gana la primera que se cumple. Efecto: libera o retiene.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (estado y motivo de cada línea).
- **Cálculo:**
  ```formula
  1. falta proveedor, precio o margen           → pendiente: Datos incompletos
  2. margen 100 %                               → lista con existencias; si no, pendiente
  3. costo de la bodega entre 0 y 1             → lista: precio libre
  4. descuento con actividad que aún no empieza → pendiente: Retenido por descuento mal montado
  5. un apoyo activo se cumple                  → lista: Cumple con el apoyo pactado
  6. margen de la línea + umbral de negociación ≥ margen de referencia
                                                → lista: Cumple el margen del producto
  7. se cumpliría con un apoyo en revisión      → pendiente: Apoyo pendiente de revisión
  8. hay apoyo y no se cumple                   → pendiente: No cumple las condiciones del apoyo
  9. hay apoyo y no se puede evaluar            → pendiente: Apoyo no evaluable por pedido
  10. un apoyo la cubriría en otra fecha        → pendiente: Apoyo fuera de vigencia
  11. ningún apoyo la cubre                     → pendiente: Sin apoyo registrado
  ```
- **Excepciones:**
  - Si varios apoyos se cumplen, se muestra el de mayor holgura sobre su objetivo; si ninguno se
    cumple, el más cercano.
  - Un apoyo sin efecto nunca es el que cumple: la línea se decide por su margen.
  - Los precios van en pesos enteros: una línea vendida a menos de $1 por debajo del precio que
    alcanza el objetivo del apoyo lo cumple (desde 2026-12-15).
  - Los márgenes se comparan con seis decimales, para que un margen igual al objetivo no falle
    por redondeo.
  - Después de esto, una línea lista a la que le falta el impuesto al licor pasa a pendiente.
  - **Umbral de negociación (desde 2026-12-21):** el margen del producto y el objetivo propio de
    un apoyo se cumplen con el margen de la línea (con su apoyo) más el
    [umbral de negociación](ajuste-criterios.md#ajuste-umbral-negociacion), como en el Cotizador.
    No baja los pisos fijos: la Excepción margen mínimo autorizado JDH, el % Margen Garantizado,
    la excepción de margen mínimo, el precio mínimo autorizado ni la excepción por categoría.
    Con una de esas excepciones sin dinero, tampoco el margen del producto lo usa. El detalle dice
    «+ umbral de negociación 1,00 punto» cuando solo con él se alcanza el objetivo.
- **Parámetro:** {{parametro:umbral_negociacion}} (Ajuste de criterios). Si no se puede leer,
  la línea necesita su objetivo completo.
- **Ejemplo:** margen óptimo 17 % y umbral de 1 punto: una línea al 16,8 % queda lista; al
  15,99 %, pendiente.
- **Desde:** Sin fecha registrada. El umbral de negociación, desde el 2026-12-21 (decisión de BI:
  si cada línea cumple con el umbral, el pedido se libera de inmediato).

## Costo del pedido distinto del costo de la bodega {#validador-costo-distinto}

- **Qué hace:** compara el costo que implica el archivo con el costo promedio de la referencia en
  la bodega del pedido (el costo con el que SIESA margina) y avisa si se alejan. No retiene el
  pedido. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (alerta «El costo del pedido no es
  el costo promedio de la bodega»).
- **Cálculo:**
  ```formula
  costo del pedido = precio × (1 − descuento) × (1 − margen de la línea)
  avisa si |costo del pedido − costo promedio de la bodega| > 1 % del costo promedio
  ```
- **Excepciones:**
  - No se calcula en líneas con margen 100 %, sin precio o margen, ni con costo de bodega 0 o 1.
  - Causas típicas: un costo que cambió, otra unidad (caja contra unidad) o un descuento que el
    archivo no trae.
- **Ejemplo:** una línea a $74.924 con 15 % de descuento y 5,12 % de margen tiene un costo de
  $60.422, el de la bodega: no avisa.
- **Desde:** 2026-11-27.

## Descuento promedio del pedido {#validador-descuento-pedido}

- **Qué hace:** muestra el descuento de cada línea y el del pedido, ponderado por valor sobre las
  líneas que lo traen. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › vista general y detalle del pedido.
- **Cálculo:**
  ```formula
  descuento del pedido = Σ(precio × cantidad × descuento) / Σ(precio × cantidad)
  ```
- **Desde:** 2026-11-27.

## Margen PV y margen recompuesto PV {#validador-margen-pv}

- **Qué hace:** cada pedido muestra dos márgenes. El **Margen PV** es el del archivo de SIESA, sin
  apoyos. El **Margen recompuesto PV** suma a cada línea su apoyo reconocido. La liberación por
  margen se evalúa siempre sobre el recompuesto. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › vista general (columnas «Margen PV» y «Margen
  recompuesto PV») y detalle del pedido.
- **Cálculo:**
  ```formula
  venta neta = precio × (1 − descuento) × cantidad
  Margen PV = Σ(venta neta × margen de la línea) / Σ(venta neta)
  Margen recompuesto PV = Σ(venta neta × margen con apoyo) / Σ(venta neta)
  objetivo del pedido = Σ(venta neta × margen objetivo) / Σ(venta neta), solo líneas con objetivo
  ```
- **Excepciones:**
  - Se pondera por la venta neta porque SIESA da el margen de cada línea sobre el precio neto del
    descuento. Ponderar por el valor bruto le daba más peso a las líneas con descuento.
  - Una línea suma con su margen con apoyo cuando la decidió un apoyo activo con dinero, lo cumpla
    o no. Un apoyo en revisión, vencido o no evaluable no cuenta, ni las excepciones de margen
    mínimo o de puntos de margen, que no traen dinero.
  - Quedan fuera de los dos márgenes las líneas sin precio, cantidad o margen, las de margen 100 %
    y las de precio libre.
- **Ejemplo:** en «Pedidos Retenidos 2», el pedido PV-02592133 tenía 0,94 % de Margen PV y todas
  sus líneas por encima del 19,97 % con apoyo; su Margen recompuesto PV es 24,07 %.
- **Desde:** 2026-12-14 para el Margen PV junto al recompuesto; la ponderación por venta neta,
  desde 2026-12-15. El margen del pedido con apoyos no tiene fecha registrada.

## Umbral de margen del pedido {#validador-umbral-pedido}

- **Qué hace:** cuando el archivo aplica el umbral **al pedido**, suma unos puntos al margen
  recompuesto del pedido completo y libera el pedido si así alcanza su objetivo. No se suma al
  margen de una línea, y las líneas conservan su motivo. Si el archivo lo aplica **por ítem**, ver
  [Umbral por ítem](validador-pedidos.md#validador-umbral-item): son excluyentes. Efecto: libera.
- **Dónde aplica:** Validador de pedidos › vista general (campo del umbral, margen con umbral y
  marca de los pedidos que libera el umbral).
- **Cálculo:**
  ```formula
  se libera si: margen recompuesto PV + umbral ≥ objetivo del pedido
  ```
- **Excepciones:**
  - El margen del pedido se evalúa siempre: con umbral 0 cuenta el margen solo.
  - Solo rescata pedidos pendientes únicamente por margen: sus líneas pendientes son «Sin apoyo
    registrado» o «No cumple las condiciones del apoyo», con un margen objetivo contra el cual
    comparar. Ver [Lo que el margen no rescata](validador-pedidos.md#validador-no-rescatables).
  - El pedido se marca como liberado por el umbral cuando su margen solo no alcanzaba el objetivo.
    Junto al campo se ve cuántos pedidos del archivo libera el umbral y no liberaría el margen
    solo.
- **Parámetro:** el umbral es de cada archivo, en puntos de margen, de 0 a 20 y todo archivo
  empieza en 0. Se prueba y se guarda dentro del archivo, desde la vista general, sin revalidar
  las líneas; desde el 2026-12-22 ya no se pide al subirlo. No está en Ajuste de criterios.
- **Ejemplo:** con umbral 0,5, un pedido al 19,5 % frente a un objetivo de 20 % queda listo.
- **Desde:** Sin fecha registrada. El alcance (pedido o ítem), desde 2026-12-16.

## Umbral por ítem {#validador-umbral-item}

- **Qué hace:** cuando el archivo aplica el umbral **a cada ítem**, suma los puntos al margen
  (con su apoyo) de cada línea por debajo de su objetivo. Si todas esas líneas alcanzan su
  objetivo así, el pedido queda listo. La línea conserva su estado y su motivo; se marca como
  cubierta por el umbral. Efecto: libera.
- **Dónde aplica:** Validador de pedidos › vista general (campo del umbral con su alcance
  «Pedido» o «Ítem») y detalle del pedido (marca en cada línea que cubre el umbral).
- **Cálculo:**
  ```formula
  línea cubierta si: margen con apoyo de la línea + umbral ≥ objetivo de la línea
  pedido listo (umbral_item) si: todas sus líneas por debajo del objetivo están cubiertas
  ```
- **Excepciones:**
  - El umbral es uno por archivo y su alcance es excluyente: o pedido o ítem. Con ítem, el margen
    del pedido se compara con su objetivo sin umbral.
  - Una línea a más de 4 puntos de su objetivo no se cubre: el pedido necesita a una persona.
  - Solo cubre líneas pendientes únicamente por margen (las mismas que rescata el umbral del
    pedido). Ver [Lo que el margen no rescata](validador-pedidos.md#validador-no-rescatables).
  - Si quedan líneas sin cubrir, el pedido aún puede salir por su margen solo o por la
    tolerancia, contando solo las líneas que el umbral no cubre.
- **Parámetro:** el mismo umbral del archivo (0 a 20 puntos) con el alcance «ítem». Se fija
  dentro del archivo, desde la vista general, y se puede probar sin guardar.
- **Ejemplo:** umbral 1 por ítem; una línea al 11,2 % con objetivo 12 % y otra al 15 % con
  objetivo 15,5 %: las dos quedan cubiertas y el pedido sale listo. Una línea al 7 % con objetivo
  12 % (5 puntos) deja el pedido para revisión.
- **Desde:** 2026-12-16.

## Tolerancia de líneas por debajo del objetivo {#validador-tolerancia}

- **Qué hace:** libera un pedido cuyo margen recompuesto (sin umbral) es 18 % o más aunque tenga
  hasta 2 líneas por debajo de su objetivo, si ninguna está a más de 4 puntos de él. Efecto:
  libera.
- **Dónde aplica:** Validador de pedidos › vista general (pedido listo por tolerancia).
- **Cálculo:**
  ```formula
  se libera si: margen recompuesto PV ≥ 18 %
                y líneas por debajo de su objetivo entre 1 y 2
                y ninguna a más de 4 puntos de su objetivo
  ```
- **Excepciones:**
  - Como el umbral, solo aplica a pedidos pendientes únicamente por margen.
  - Se prueba después del umbral: si el margen con umbral ya alcanza el objetivo, el pedido sale
    liberado por margen.
- **Parámetro:** 18 %, 2 líneas y 4 puntos son valores de la configuración del servidor (los
  cambia TI). Los vigentes se ven en la página «Reglas» del validador.
- **Ejemplo:** objetivo 12 %, una línea al 8 % y el pedido al 18 % o más: pasa. Con 3 líneas por
  debajo, o una a más de 4 puntos, queda retenido.
- **Desde:** Sin fecha registrada.

## Línea muy por debajo de su objetivo {#validador-bajo-objetivo}

- **Qué hace:** si una línea pendiente está a más de 4 puntos por debajo de su margen objetivo
  (con su apoyo), el pedido no se libera por su margen, ni por el umbral ni por la tolerancia.
  Solo una persona puede aprobarlo. Efecto: alerta.
- **Dónde aplica:** Validador de pedidos › detalle del pedido (alerta «Producto muy por debajo de
  su margen objetivo»).
- **Cálculo:**
  ```formula
  puntos por debajo = margen objetivo − margen con apoyo de la línea
  alerta si: puntos por debajo > 4
  ```
- **Excepciones:** exactamente 4 puntos aún se tolera. No aplica a líneas listas ni a las de
  margen 100 %.
- **Parámetro:** 4 puntos, de la configuración del servidor (los cambia TI). El valor vigente se
  ve en la página «Reglas» del validador.
- **Desde:** Sin fecha registrada.

## Lo que el margen del pedido no rescata {#validador-no-rescatables}

- **Qué hace:** ni el umbral ni la tolerancia liberan un pedido que necesita a una persona.
  Efecto: retiene.
- **Dónde aplica:** Validador de pedidos › vista general (el pedido sigue «Pendiente de
  validación»).
- **Excepciones:** el pedido queda pendiente, sea cual sea su margen, si tiene:
  - una línea sin el impuesto al licor que debe;
  - una línea retenida por descuento mal montado;
  - una línea con margen 100 % sin existencias;
  - una línea pendiente por otra razón que no sea margen: datos incompletos, apoyo en revisión,
    fuera de vigencia o no evaluable;
  - una línea pendiente sin margen objetivo contra el cual comparar, o sin precio o cantidad;
  - una línea a más de 4 puntos por debajo de su objetivo;
  - o si el pedido no tiene margen ni objetivo calculables.
- **Desde:** Sin fecha registrada.

## Cuándo se libera un pedido {#validador-liberacion-pedido}

- **Qué hace:** decide el estado del pedido completo. Un pedido está listo para liberación si
  todas sus líneas lo están, si su margen (con el umbral) alcanza el objetivo o si entra en la
  tolerancia. Si no, queda pendiente de validación. Efecto: libera o retiene.
- **Dónde aplica:** Validador de pedidos › vista general (estado del pedido y por qué se libera:
  líneas, margen, tolerancia o manual).
- **Cálculo:**
  ```formula
  1. aprobado a mano                       → liberado (manual)
  2. una línea al 100 % sin existencias    → pendiente
  3. todas las líneas listas               → listo (líneas)
  4. umbral por ítem cubre las líneas      → listo (umbral_item, solo con alcance ítem)
  5. margen + umbral ≥ objetivo            → listo (margen; con alcance ítem, sin umbral)
  6. tolerancia                            → listo (tolerancia)
  7. lo demás                              → pendiente
  ```
- **Excepciones:** en la vista general el pedido solo dice su estado; las alertas se ven en el
  desglose de cada referencia del detalle.
- **Desde:** Sin fecha registrada.

## Aprobación manual {#validador-aprobacion-manual}

- **Qué hace:** quien gestiona el validador marca pedidos como liberados, pendientes o listos, en
  bloque y con una nota opcional. Efecto: libera.
- **Dónde aplica:** Validador de pedidos › vista general (selección de pedidos y «Liberado»).
- **Excepciones:**
  - Se marcan todos los pedidos enviados o ninguno: si uno ya está liberado, no se marca ninguno.
  - La marca es del pedido: sus líneas conservan su estado y motivo.
  - Revalidar el archivo conserva las marcas. Quitar la marca devuelve el pedido a lo que diga la
    validación.
  - Es la única forma de liberar un pedido con un producto en margen 100 % sin existencias, sin
    el impuesto al licor o con una línea a más de 4 puntos de su objetivo.
- **Desde:** Sin fecha registrada.

## Orden de los pedidos {#validador-orden-pedidos}

- **Qué hace:** por defecto lista primero los pedidos con alguna línea sin apoyo, y dentro de cada
  grupo por margen recompuesto de menor a mayor; los pedidos sin margen van al final. Dentro de
  cada pedido van primero las líneas sin apoyo y luego por su margen del archivo, de menor a
  mayor. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › vista general y detalle del pedido.
- **Excepciones:**
  - También se puede ordenar por margen del pedido (de menor a mayor o al revés) o por
    consecutivo, el número del PV: PV-02592133 es 2592133 y PV-9 va antes que PV-10.
  - Los pedidos sin margen, o los documentos leídos sin número, van al final en los dos sentidos.
  - Dentro de un pedido, las líneas se pueden ordenar por «Margen en pedido» (con el apoyo, cuando
    lo hay), de menor a mayor o al revés; las que no tienen margen van al final. El orden de los
    pedidos por margen recompuesto no mueve las líneas, y el de las líneas no mueve los pedidos.
- **Desde:** Sin fecha registrada. El orden por margen y por consecutivo desde 2026-11-23. El orden
  de las líneas de un pedido desde 2026-12-22.

## Equipo del vendedor {#validador-equipo-vendedor}

- **Qué hace:** le asigna a cada pedido el equipo de su vendedor, para filtrar por uno o varios
  equipos y ver lo retenido de todos sus vendedores. Efecto: informa.
- **Dónde aplica:** Validador de pedidos › vista general (filtro «Equipo» y equipo junto al
  vendedor de cada pedido).
- **Excepciones:**
  - El archivo solo trae el nombre del vendedor («Nombre vendedor cliente»): el equipo se busca por
    ese nombre en el maestro de vendedores del DWH, sin importar mayúsculas, espacios ni tildes.
  - Si el nombre está dos veces en el maestro, gana el vendedor activo.
  - Un vendedor que no está en el maestro deja el pedido sin equipo: no sale al filtrar por
    ninguno.
  - El filtro no cambia el estado ni el margen de ningún pedido. Si el DWH no responde, el
    validador funciona igual, sin el filtro.
- **Desde:** 2026-12-16.
