---
titulo: Liquidación de apoyos
resumen: Cómo se calcula cada mes cuánto debe reconocer cada proveedor por las ventas apoyadas, el margen recompuesto con ese dinero, y cómo se cierra y se reabre un mes.
modulos: [liquidacion-apoyos]
orden: 40
---

La liquidación cruza, línea por línea, las ventas del mes con los apoyos del maestro que las
cubrían el día de la venta, y dice cuánto le debe cada proveedor a JDH. Reemplaza la liquidación
que BI hacía en Excel. Cada mes se liquida dos veces, una con cada costo: la cotización del
proveedor y el costo de inventario facturado. Los tipos de apoyo y su alcance están en
[Apoyos de proveedores](apoyos-proveedores.md).

## Mes que se liquida {#liquidacion-periodo}

- **Qué hace:** liquida un mes calendario completo. Se cierra el mes vencido (en diciembre,
  noviembre); el mes en curso se puede calcular como vista previa.
- **Dónde aplica:** Liquidación de apoyos › selector de mes.
- **Excepciones:**
  - La liquidación empieza en octubre de 2026 (configuración del servidor): los apoyos de antes no
    están cargados en la plataforma. Un mes anterior o uno que no ha empezado no se liquida.
  - La pantalla ofrece siempre el mes en curso y el vencido, aunque no se hayan calculado, y los
    meses ya guardados.
  - Una tarea diaria, de lunes a sábado después de la carga de ventas, recalcula el mes en curso y
    el vencido, con cada costo que no esté cerrado.
- **Desde:** 2026-11-24. Decisión de BI: la liquidación pasa del Excel a la plataforma.

## Ventas que entran {#liquidacion-ventas}

- **Qué hace:** toma del DWH todas las líneas de venta y devolución del mes de las referencias que
  algún apoyo puede cubrir. Las devoluciones restan: entran con cantidad y valores negativos y
  descuentan apoyo.
- **Dónde aplica:** Liquidación de apoyos › líneas y referencias.
- **Excepciones:**
  - La referencia NC530535 (descuentos comerciales) no es venta y no entra. Tampoco las líneas con
    cantidad 0.
  - Una línea sin valor de venta (obsequio, consumo interno, servicio) no se liquida, pero cuenta
    en las ventas de la referencia.
  - La devolución cuenta el día en que se hizo, no el de la venta original.
  - El cliente de cada línea se busca por su sucursal en el maestro de clientes (nunca solo por
    NIT, porque hay NIT repetidos).
- **Desde:** 2026-11-24.

## Apoyos que se cobran {#liquidacion-apoyos-que-cuentan}

- **Qué hace:** de cada línea toma los apoyos que la cubrían el día de la venta: Apoyo táctico y
  Actividad descuento temporal, financiados por el proveedor, no anulados, encendidos y vigentes
  ese día.
- **Dónde aplica:** Liquidación de apoyos › líneas (cada apoyo aplicado, con su estado).
- **Excepciones:**
  - La Excepción margen JDH nunca se cobra: es rentabilidad de JDH, no dinero del proveedor.
    Tampoco un apoyo financiado por JDH.
  - El alcance se compara con la sucursal que compró (cliente, grupo, sucursal, regional, canal,
    unidad de negocio, bodega y bodegas promocionales), no con la unión de las sucursales del
    cliente. Ver [Alcance](apoyos-proveedores.md#apoyo-alcance).
  - Un apoyo de una referencia cubre esa referencia sea cual sea su proveedor. Un apoyo sin
    referencia cubre todas las del proveedor según el maestro de productos.
  - Un apoyo escrito con el nombre de la bodega en vez de su código también aplica.
  - Un apoyo en revisión se lista, pero no se cobra (ver
    [Lo que no se cobra](liquidacion-apoyos.md#liquidacion-no-se-cobra)).
- **Desde:** 2026-11-24. Decisión de BI.

## Jerarquía y apoyos repetidos {#liquidacion-jerarquia}

- **Qué hace:** cuando varios apoyos cubren la misma venta, el del nivel de cliente más específico
  deja fuera a los otros, las copias del mismo apoyo cuentan una vez y los apoyos distintos se
  suman.
- **Dónde aplica:** Liquidación de apoyos › líneas (marca «Varios apoyos distintos sumados»).
- **Excepciones:**
  - Jerarquía: el apoyo de la sucursal de la venta (NIT-sucursal) deja fuera al del NIT y al del
    grupo; sin él, el del NIT deja fuera al del grupo. Los apoyos sin cliente no entran en la
    jerarquía.
  - Son copias del mismo apoyo las que tienen igual clase, tipo, valor, unidad, margen garantizado
    y referencia (por ejemplo, las copias de un grupo empresarial, o un apoyo de grupo y otro del
    NIT). Se queda la del propio cliente.
  - La copia que crea una solicitud de margen proveedor reemplaza al apoyo base para ese cliente:
    nunca se suman (ver
    [Solicitud de margen proveedor](excepciones-margen.md#apoyo-interno-efecto-proveedor)).
- **Desde:** 2026-11-24. Decisión de BI.

## Costo con el que se liquida {#liquidacion-costo-base}

- **Qué hace:** cada mes se calcula con dos costos, y cada uno se guarda, se consulta, se descarga,
  se cierra y se reabre por separado:
  - **Costo cotización proveedor:** la cotización del proveedor en SIESA vigente el día de la
    venta, por unidad o por kilo.
  - **Costo inventario (facturado):** el costo de inventario de la línea vendida.
- **Dónde aplica:** Liquidación de apoyos › selector de costo; líneas (costo usado y de dónde
  salió).
- **Cálculo:**
  ```formula
  costo cotización = costo bruto de la cotización vigente el día de la venta
  costo inventario = costo de la línea / cantidad
  ```
- **Excepciones:**
  - Cotización: se toma la del C.O. de la venta; si no hay, la que no tiene C.O.; si tampoco, la
    mayor. Si ninguna estaba vigente ese día, la última activada antes de esa fecha.
  - Una referencia que se maneja en kilos usa la cotización por kilo; si no la hay, la de unidad.
  - Sin cotización se usa el costo de la factura y la línea queda marcada «Sin cotización del
    proveedor: costo de la factura».
  - Este costo no lleva el incremento de la familia ni las reglas de sucursal del proveedor de
    Ajuste de criterios: no es el costo del Cotizador.
- **Desde:** 2026-11-24. Decisión de BI: liquidar con los dos costos.

## Precio lista de la liquidación {#liquidacion-precio-lista}

- **Qué hace:** calcula el precio lista con el que se valoran los apoyos sobre precio lista y el
  descuento real: el costo elegido al margen Food Service de la referencia, sea cual sea el canal
  del cliente.
- **Dónde aplica:** Liquidación de apoyos › líneas (precio lista en el detalle del apoyo).
- **Cálculo:**
  ```formula
  precio lista = costo / (1 − margen Food Service de la referencia)
  ```
- **Excepciones:** sin margen Food Service no hay precio lista, y un apoyo sobre precio lista queda
  «No se pudo calcular».
- **Desde:** 2026-11-24. Decisión de BI.

## Valor del apoyo por unidad {#liquidacion-valor-por-unidad}

- **Qué hace:** calcula el dinero del proveedor por unidad de inventario vendida, siempre con el
  costo elegido, y lo multiplica por la cantidad de la línea.
- **Dónde aplica:** Liquidación de apoyos › líneas (valor por unidad y apoyo de cada línea).
- **Cálculo:**
  ```formula
  % Apoyo en Costo                  = costo × % liquidado
  % Apoyo en Precio Lista           = precio lista × % liquidado
  $ Apoyo en Costo o en Precio Lista = valor por unidad
  $ Costo Apoyado                   = máximo(0, costo − costo apoyado)
  % Margen Garantizado              = costo × (margen garantizado − mínimo del proveedor) / (1 − mínimo del proveedor)
  apoyo de la línea                 = valor por unidad × cantidad
  ```
- **Excepciones:**
  - Un valor por caja se divide por la unidad de empaque del apoyo o, si no la trae, la del
    maestro de productos (vacía cuenta como 1). Un valor por kilo se multiplica por los kilos de
    cada unidad vendida; sin kilos en la venta no se calcula.
  - El % liquidado sale de la regla siguiente
    ([Descuento real](liquidacion-apoyos.md#liquidacion-descuento-real)).
  - % Margen Garantizado: el mínimo del proveedor es el del apoyo o, si no trae uno, el Mínimo
    apoyado por proveedor. Es una parte fija del costo, no depende del precio al que se vendió, y
    nunca es negativa.
  - Una devolución da un apoyo negativo.
- **Parámetro:** {{parametro:minimo_apoyado_proveedor}} (Ajuste de criterios), para el % Margen
  Garantizado sin mínimo propio.
- **Ejemplo:** costo 1.000, % Margen Garantizado del 18 % y mínimo 13 %: 1.000 × 5 % / 87 % =
  57,47 por unidad. 10 unidades vendidas y 2 devueltas en el mes suman 8 × 57,47 = 459,77.
- **Desde:** 2026-11-24. El mínimo general del % Margen Garantizado se usa desde el 2026-12-10.

## Descuento real en los apoyos en % {#liquidacion-descuento-real}

- **Qué hace:** en los apoyos en % (sobre costo o sobre precio lista), si el cliente quedó
  facturado por encima del precio negociado, el % del proveedor baja en los puntos de descuento que
  el cliente no recibió.
- **Dónde aplica:** Liquidación de apoyos › líneas (% negociado, % liquidado y marca «El cliente
  recibió menos descuento del negociado»).
- **Cálculo:**
  ```formula
  apoyo negociado = costo × %  (en % Apoyo en Precio Lista: precio lista × %)
  precio negociado = precio lista − apoyo negociado
  descuento negociado = 1 − precio negociado / precio lista
  descuento otorgado = 1 − precio facturado / precio lista
  % liquidado = máximo(0, % − máximo(0, descuento negociado − descuento otorgado))
  ```
- **Excepciones:**
  - Desde 2026-12-17 el precio negociado es el precio lista menos el apoyo también cuando el
    apoyo trae una Excepción margen mínimo autorizado JDH: ese mínimo es el piso de margen de JDH,
    no el precio que se negoció con el proveedor. Antes se tomaba (costo − apoyo negociado) /
    (1 − margen autorizado), y el % se recortaba aunque el cliente hubiera recibido todo el
    descuento.
  - El precio facturado es la venta neta de la línea dividida por su cantidad.
  - Una diferencia menor de 0,01 puntos es redondeo: se liquida el % completo.
  - Sin precio lista o sin precio facturado se liquida el % completo.
- **Ejemplo:** costo 1.000 y margen Food Service 20 %: precio lista 1.250. Un % Apoyo en Precio
  Lista del 10 % da un precio negociado de 1.125 (10 % de descuento). Facturado a 1.187,50 (5 % de
  descuento), el proveedor paga 5 %: 62,50 por unidad en vez de 125.
- **Desde:** 2026-11-24. Decisión de BI.

## Cantidad mínima del mes {#liquidacion-cantidad-minima}

- **Qué hace:** un apoyo con cantidad mínima solo paga si lo que el cliente compró de esa
  referencia en el mes la alcanza.
- **Dónde aplica:** Liquidación de apoyos › líneas (estado «No cumplió la cantidad mínima del
  mes»).
- **Excepciones:** la cantidad del mes se cuenta por apoyo, NIT y referencia, con las
  devoluciones restando. Si no la alcanza, ninguna línea del mes de ese cliente cobra ese apoyo.
- **Desde:** 2026-11-24.

## Lo que no se cobra {#liquidacion-no-se-cobra}

- **Qué hace:** calcula y muestra el apoyo de las líneas que no se le cobran al proveedor, aparte
  de lo que sí se cobra.
- **Dónde aplica:** Liquidación de apoyos › columna «No liquidado»; descarga, hoja «No
  liquidados».
- **Excepciones:** no se cobra, y la línea dice por qué:
  - Apoyo en revisión.
  - Apoyo con escalas: se liquida a mano.
  - Ya descontado en la factura del proveedor (forma de liquidación pie de factura o costo neto
    facturado).
  - No cumplió la cantidad mínima del mes.
  - No se pudo calcular (sin costo, sin valor, sin margen para el precio lista o sin kilos).
- **Pendiente:** conciliar contra la nota crédito que manda el proveedor; liquidar las
  negociaciones especiales tipo «Lima», los rebates y los presupuestos; publicar la liquidación al
  DWH.
- **Desde:** 2026-11-24.

## Margen y margen recompuesto {#liquidacion-margen-recompuesto}

- **Qué hace:** muestra el margen de las ventas de cada referencia apoyada y el margen con el
  dinero del proveedor de vuelta, por línea, por referencia y por proveedor.
- **Dónde aplica:** Liquidación de apoyos › resumen por proveedor, referencias y líneas.
- **Cálculo:**
  ```formula
  margen = (venta − costo) / venta
  margen recompuesto = (venta − costo + apoyo liquidado) / venta
  ```
- **Excepciones:**
  - Venta es la venta neta antes de IVA y costo el costo de inventario facturado, de todas las
    ventas del mes de la referencia (devoluciones restando), no solo de las líneas apoyadas.
  - Venta y costo son los mismos con los dos costos de liquidación; solo cambia el apoyo.
  - Solo suma el apoyo que se cobra; lo no liquidado no recompone el margen.
  - El resumen ordena los proveedores del que más debe al que menos.
- **Ejemplo:** una referencia vendió 10.000.000 con costo 9.000.000 y su apoyo liquidado es
  500.000: margen 10 % y margen recompuesto 15 %.
- **Desde:** 2026-11-24.

## Consulta, desglose y descarga {#liquidacion-consulta}

- **Qué hace:** muestra el mes por proveedor, por referencia y por línea, dice dónde vuelve el
  dinero del proveedor y lo descarga en Excel.
- **Dónde aplica:** Liquidación de apoyos › resumen, referencias, líneas, desglose y descarga.
- **Excepciones:**
  - El desglose suma las líneas apoyadas (venta, costo y apoyo) por regional, unidad de negocio,
    vendedor o cliente, del que más apoyo trae al que menos.
  - Las líneas se filtran por proveedor, referencia, NIT y estado del apoyo. Las filas sin código
    de proveedor se pueden pedir aparte.
  - El Excel trae tres hojas: Resumen (por referencia), Detalle ventas y No liquidados, de un
    proveedor o de todos, y dice si el mes está en borrador o cerrado.
  - Los montos se guardan en centavos y el % liquidado con seis decimales.
- **Desde:** 2026-11-24.

## Recalcular, cerrar y reabrir {#liquidacion-cierre}

- **Qué hace:** recalcular reemplaza el borrador del mes con las ventas y los apoyos de hoy.
  Cerrar lo calcula por última vez y congela la foto. Reabrir lo devuelve a borrador.
- **Dónde aplica:** Liquidación de apoyos › recalcular, cerrar y reabrir.
- **Excepciones:**
  - Recalcular rehace los dos costos que no estén cerrados, con una sola lectura del DWH. No se
    recalcula un costo cerrado: primero se reabre.
  - Solo se cierra un mes terminado. Se cierra un costo a la vez; el otro sigue abierto.
  - Un mes cerrado no cambia aunque después editen los apoyos, cambie Ajuste de criterios o
    lleguen ventas: cada línea guarda el apoyo como era (versión, tipo, valor y vigencia).
  - Si la página se cierra o la conexión se corta mientras calcula, el cálculo sigue hasta
    guardarse; al volver se ve el resultado.
  - Consultar y descargar: quien tiene permiso de lectura en Liquidación de apoyos. Recalcular y
    cerrar: quien lo gestiona. Reabrir: solo el líder o el responsable de BI y los administradores
    de la plataforma. El módulo es solo de BI.
- **Desde:** 2026-11-24. Decisión de BI.
