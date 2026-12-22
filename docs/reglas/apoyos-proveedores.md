---
titulo: Apoyos de proveedores
resumen: Qué tipos de apoyo existen, cuánto dinero pone el proveedor en cada uno, a quién aplican y cuál gana cuando varios cubren la misma referencia.
modulos: [apoyos, cotizador, validador-pedidos, actualizacion-listas, listas-principales]
orden: 20
---

Un apoyo es dinero que el proveedor pone por unidad (o un margen mínimo que JDH autoriza) para
un alcance de clientes y referencias, con una vigencia. Todas las cuentas van por **unidad de
inventario** y usan el mismo costo del Cotizador. Las reglas generales de costo, margen mínimo,
precio mínimo y precio óptimo están en [Costos y márgenes](costos-y-margenes.md); aquí va lo que
cambia cuando hay un apoyo.

## Clases y tipos de apoyo {#apoyo-clases-y-tipos}

- **Qué hace:** define con qué clase y tipo se puede crear o cargar un apoyo. Solo se crean tres
  clases, cada una con sus tipos:
  - **Apoyo táctico:** % Apoyo en Costo, % Apoyo en Precio Lista, $ Apoyo en Costo, $ Apoyo en
    Precio Lista, $ Costo Apoyado y % Margen Garantizado.
  - **Actividad descuento temporal:** solo los cuatro primeros (% Apoyo en Costo, % Apoyo en
    Precio Lista, $ Apoyo en Costo y $ Apoyo en Precio Lista).
  - **Excepción JDH:** Margen mínimo autorizado, Margen mínimo por categoría y Precio
    mínimo autorizado (2026-12-16), sin dinero del proveedor.
- **Dónde aplica:** Maestro de apoyos › creación, edición y carga masiva; Cotizador, Validador
  de pedidos, Actualización de listas › apoyos que se aplican.
- **Excepciones:**
  - No hay un tipo «% descuento»: un descuento porcentual del proveedor se carga como % Apoyo en
    Costo o como % Apoyo en Precio Lista, según la base sobre la que lo da. El antiguo «Precio
    apoyado sin IVA» (precio neto) es hoy el % Margen Garantizado.
  - Rebate y Presupuesto siguen guardados pero no se crean ni se aplican en ningún módulo. Lista
    especial, Recuperación de cliente y Liquidación de inventario se descontinuaron.
  - Los tipos Puntos de margen y % sobre ventas ya no se ofrecen. Si un apoyo viejo trae Puntos
    de margen, exige como margen mínimo el margen lista menos los puntos pactados. El % sobre
    ventas se liquida por periodo y nunca se evalúa por pedido.
  - Un apoyo anulado, desactivado (interruptor apagado) o de una clase que no está entre las tres
    nunca se aplica.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2 (tres clases; nuevo $ Apoyo en
  Precio Lista).

## Costo, precio lista y unidad del apoyo {#apoyo-costo-y-precio-lista}

- **Qué hace:** fija la base con la que se calcula el dinero de cualquier apoyo: el costo de la
  referencia y el precio lista del cliente, los dos por unidad de inventario.
- **Dónde aplica:** Maestro de apoyos › cifras del apoyo; Cotizador, Validador de pedidos,
  Actualización de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  costo = costo efectivo del Cotizador × (1 + incremento de costo de la familia)
  precio lista = costo / (1 − margen óptimo del producto en la lista de margen del cliente)
  valor por unidad = valor por caja / unidad de empaque del maestro de productos
  ```
- **Excepciones:**
  - El costo sale del DWH con la regla del Cotizador y se actualiza de lunes a viernes tras la
    carga de abastecimiento; una carga masiva lo asigna al guardar. Sin costo del DWH se usa el costo
    de referencia guardado con el apoyo.
  - Un apoyo para todos los clientes se costea con la lista 1 (el mayor de sus 17 bodegas) y la
    familia Generales. Un cliente con varias sucursales toma el mayor de sus planes.
  - La lista de margen es la del cliente (Market Apartadó, Masivo Food, Mayoristas o Food
    Service). Sin cliente, si todos los canales del apoyo son Mayoristas, Mayoristas; si no, Food
    Service.
  - Una unidad de empaque vacía cuenta como 1 (la referencia ya es la caja).
- **Ejemplo:** NIT 900635048, referencia 9951: 189.944 × 1,004 = 190.703,78, el mismo costo del
  Cotizador.
- **Desde:** 2026-11-18. Decisión de BI: el costo del apoyo lleva el incremento de la familia de
  la lista del cliente, igual que el Cotizador. La unidad de inventario rige desde el
  2026-11-17.

## % Apoyo en Costo {#apoyo-porcentaje-costo}

- **Qué hace:** el proveedor pone un porcentaje del costo por cada unidad.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo; Cotizador, Validador de pedidos, Actualización
  de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  apoyo = costo × % del apoyo
  ```
- **Ejemplo:** costo 4.920 y 5 % sobre el costo: apoyo 246 por unidad.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2.

## % Apoyo en Precio Lista {#apoyo-porcentaje-precio-lista}

- **Qué hace:** el proveedor pone un porcentaje del precio lista del cliente. Ese valor en pesos
  se resta del costo como cualquier otro apoyo.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo; Cotizador, Validador de pedidos, Actualización
  de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  apoyo = precio lista × % del apoyo
  precio lista = costo / (1 − margen óptimo del cliente)
  ```
- **Excepciones:**
  - En el Validador de pedidos, un apoyo sin costo del DWH ni costo y precio lista de referencia
    toma el precio del pedido como precio lista. Esa aproximación solo puede quedarse corta, nunca pasarse.
- **Ejemplo:** costo 4.920, precio lista 6.000 y 10 % sobre el precio lista: apoyo 600 por unidad.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2.

## $ Apoyo en Costo {#apoyo-valor-costo}

- **Qué hace:** el proveedor pone un valor fijo en pesos por unidad, que se resta del costo.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo; Cotizador, Validador de pedidos, Actualización
  de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  apoyo = valor del apoyo por unidad
  ```
- **Excepciones:**
  - Si el valor está por caja, se divide por la unidad de empaque del maestro de productos.
- **Ejemplo:** 1.800 por caja de 12 unidades: apoyo 150 por unidad.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2.

## $ Apoyo en Precio Lista {#apoyo-valor-precio-lista}

- **Qué hace:** el proveedor pone un valor fijo en pesos por unidad sobre el precio lista. Para la
  cuenta es lo mismo que el $ Apoyo en Costo: ese valor sale del precio lista y se resta del
  costo.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo; Cotizador, Validador de pedidos, Actualización
  de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  apoyo = valor del apoyo por unidad
  ```
- **Excepciones:**
  - Si el valor está por caja, se divide por la unidad de empaque del maestro de productos.
- **Desde:** 2026-11-17. Decisión de BI: tipo nuevo de las reglas de apoyos v2.

## $ Costo Apoyado {#apoyo-costo-apoyado}

- **Qué hace:** el proveedor pacta el costo al que JDH debe quedar (costo apoyado). Pone la
  diferencia entre el costo de hoy y ese costo apoyado.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo; Cotizador, Validador de pedidos, Actualización
  de listas › apoyo de la línea.
- **Cálculo:**
  ```formula
  apoyo = costo − costo apoyado
  ```
- **Excepciones:**
  - Si el costo apoyado queda por encima del costo de hoy, el apoyo vale 0: no sube el precio y
    deja de contar hasta que el costo vuelva a subir. El maestro lo avisa; en el validador sale
    como «Apoyo sin efecto», que nunca libera una línea, y en el Cotizador y Actualización de
    listas se lista como «Apoyo sin efecto» sin aplicarse.
  - Con una Excepción margen mínimo autorizado JDH, el precio mínimo es el costo apoyado llevado
    a ese margen.
- **Ejemplo:** referencia 22506: costo apoyado 118.400 y precio apoyado sugerido 147.757, margen
  recompuesto 1 − 118.400 / 147.757 = 19,9 %. Con una excepción JDH del 10 %, precio mínimo
  118.400 / 0,90 = 131.556.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2. El apoyo por encima del costo cuenta
  como 0 desde el 2026-11-18.

## % Margen Garantizado {#apoyo-margen-garantizado}

- **Qué hace:** el proveedor garantiza un margen (margen garantizado óptimo, que se escribe en el
  Valor apoyo). Con el mínimo del proveedor se calcula el **precio apoyado**, y el proveedor pone
  lo que falta para que a ese precio el margen con apoyo sea exactamente el garantizado. Es un
  monto fijo por unidad: no cambia con el precio al que se venda.
- **Dónde aplica:** Maestro de apoyos › $ Apoyo y precios apoyados; Cotizador › precio mínimo y
  óptimo de la línea; Validador de pedidos › margen con apoyo; Actualización de listas y Listas
  principales › precios con apoyo.
- **Cálculo:**
  ```formula
  precio apoyado = costo / (1 − mínimo del proveedor)
  apoyo = costo − precio apoyado × (1 − margen garantizado)
  apoyo = costo × (margen garantizado − mínimo del proveedor) / (1 − mínimo del proveedor)
  precio mínimo = techo(precio apoyado)
  precio óptimo = techo(costo / (1 − margen óptimo del cliente) − apoyo)
  ```
- **Excepciones:**
  - El mínimo del proveedor es el del apoyo o, si el apoyo no trae uno, el Mínimo apoyado por
    proveedor general (ver la regla siguiente).
  - El margen garantizado es el margen que debe alcanzar la línea en el Cotizador, el Validador
    de pedidos y las listas. Si el apoyo trae una Excepción margen mínimo autorizado JDH, manda
    esa.
  - Vender por debajo del precio apoyado deja el margen con apoyo bajo el garantizado, porque el
    proveedor no pone más.
  - En el Validador de pedidos la parte del costo que pone el proveedor es fija:
    (margen garantizado − mínimo) / (1 − mínimo). Un apoyo que no paga nada porque la línea ya
    está en el margen garantizado o por encima se cumple igual.
  - El precio óptimo usa el margen óptimo del producto para el cliente (no el garantizado) y
    nunca queda por debajo del precio mínimo.
  - Un apoyo leído sin mínimo del proveedor (regla anterior al 2026-12-10, que hoy no le queda a
    ningún apoyo) garantizaba el margen a cualquier precio: el proveedor ponía
    máximo(0, costo − precio de venta × (1 − margen garantizado)), el precio óptimo era el
    precio lista y no había precio mínimo.
- **Parámetro:** {{parametro:minimo_apoyado_proveedor}} (Ajuste de criterios), para los apoyos
  sin mínimo propio.
- **Ejemplo:** referencia 28530, cliente EL CORREO LLANOGRANDE, lista 257 (verificado en
  producción el 2026-12-14):
  - costo 48.547 × 1,004 = 48.741,19;
  - margen garantizado 18 %, mínimo del proveedor 4,82 %;
  - apoyo = 48.741,19 × (18 % − 4,82 %) / (1 − 4,82 %) = 48.741,19 × 13,85 % = 6.749,41;
  - precio mínimo = 48.741,19 / (1 − 4,82 %) = 51.209,49, redondeado hacia arriba 51.210;
  - precio lista al 18 % del maestro de márgenes = 48.741,19 / 0,82 = 59.440,47;
  - precio óptimo = 59.440,47 − 6.749,41 = 52.691,06, redondeado hacia arriba 52.692;
  - margen con apoyo: 18 % al precio mínimo y 20,31 % al precio óptimo.
- **Desde:** 2026-11-23. Decisión de BI: el mínimo del proveedor fija el precio apoyado y el apoyo
  queda fijo. El 2026-12-10 el margen garantizado pasó al Valor apoyo y el mínimo del proveedor se
  volvió opcional, con el mínimo general cuando falta.

## Mínimo apoyado por proveedor {#apoyo-minimo-del-proveedor}

- **Qué hace:** es el margen mínimo con el que trabaja un % Margen Garantizado. Fija su precio
  apoyado y es el margen mínimo de la línea en cotización, liberación de pedidos y actualización
  de listas.
- **Dónde aplica:** Maestro de apoyos › margen mínimo camarón; Cotizador, Validador
  de pedidos, Actualización de listas › % Margen Garantizado.
- **Cálculo:**
  ```formula
  mínimo del proveedor = el del apoyo; si está vacío, el Mínimo apoyado por proveedor general
  ```
- **Excepciones:**
  - El del apoyo puede ser 0 % o negativo (una excepción que asume el proveedor, con precio por
    debajo del costo) y debe ser menor que el margen garantizado. Va entre −100 % y 100 %.
  - Sin mínimo propio, el margen garantizado debe ser mayor que el general; si no, el proveedor no
    pondría nada y el apoyo no se guarda.
  - El valor general se lee en vivo: si BI lo cambia, los apoyos sin mínimo propio lo toman desde
    la siguiente cotización, pedido o actualización de lista. Las cotizaciones guardadas conservan
    sus precios hasta refrescarse.
  - Para bajar el mínimo en una cotización puntual, el vendedor pide una solicitud de margen
    proveedor desde la línea; se decide en Excepciones de margen y, aprobada, crea una copia del
    apoyo para ese cliente con el mínimo aprobado.
  - No es lo mismo que la Excepción margen mínimo autorizado JDH: este margen lo asume el
    proveedor; aquella, JDH.
- **Parámetro:** {{parametro:minimo_apoyado_proveedor}} (Ajuste de criterios).
- **Ejemplo:** costo 1.000, mínimo general 13 % y margen garantizado 18 %: precio apoyado 1.149,43
  y apoyo 57,47 por unidad.
- **Desde:** 2026-12-10. Decisión de BI: el mínimo del proveedor es opcional y, vacío, se usa el
  general.

## Excepción margen mínimo autorizado JDH {#apoyo-excepcion-margen-jdh}

- **Qué hace:** JDH autoriza bajar el margen hasta un mínimo sin dinero del proveedor. Va como
  clase propia (Excepción JDH, tipo Margen mínimo autorizado) o como un campo opcional en
  cualquier otro tipo, donde fija el precio mínimo y el piso de margen de ese apoyo.
- **Dónde aplica:** Maestro de apoyos › precio apoyado mínimo; Cotizador › margen mínimo y precio
  mínimo de la línea; Validador de pedidos › margen exigido; Actualización de listas y Listas
  principales › precio mínimo.
- **Cálculo:**
  ```formula
  precio mínimo = (costo − apoyo) / (1 − margen mínimo autorizado)
  precio mínimo en $ Costo Apoyado = costo apoyado / (1 − margen mínimo autorizado)
  ```
- **Excepciones:**
  - La clase Excepción JDH no trae dinero: en el Cotizador solo aplica si ningún apoyo con
    dinero cubre la línea, y entre varias gana la de margen más bajo. En el validador se compara
    el margen del pedido contra el mínimo autorizado.
  - Las aprobaciones de apoyos internos (margen apoyado pedido desde la cotización o el panel)
    crean apoyos de esta clase para ese cliente y esa referencia.
  - Las Condiciones Especiales del libro de apoyos siguen cargadas en el Maestro de apoyos, pero
    ni el Cotizador ni el Validador de pedidos las aplican.
  - Reemplaza al antiguo % Apoyo JDH, que ya no mueve las cifras.
- **Ejemplo:** costo 10.000, apoyo de 500 y margen mínimo autorizado 10 %: precio mínimo
  9.500 / 0,90 = 10.555,56.
  - **Quién autoriza** (desde el 2026-12-22): al crear a mano una Excepción JDH (margen mínimo,
    precio mínimo o por categoría) se puede decir quién la autorizó, entre los mismos directores
    de las solicitudes de margen. Es opcional: vacío quiere decir que la gestionó BI. No cambia
    ningún cálculo, y se puede filtrar por él en el Maestro de apoyos.
  - La clase se llamaba «Excepción margen JDH» hasta el 2026-12-22; los archivos con ese nombre
    se siguen leyendo.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2. Se puede escribir en cualquier tipo
  desde el 2026-12-07.

## Excepción JDH por categoría {#apoyo-excepcion-margen-categoria}

- **Qué hace:** fija, para un cliente, el margen mínimo de todos los productos de una categoría
  del maestro de productos. No va por proveedor ni por referencia: se basa en la categoría de
  cada producto. Es una excepción de margen JDH (sin dinero del proveedor).
- **Dónde aplica:** Maestro de apoyos › nuevo apoyo (clase Excepción JDH, tipo Margen
  mínimo por categoría); Cotizador › margen mínimo y precio mínimo de la línea; Validador de
  pedidos › margen exigido de la línea.
- **Cálculo:**
  ```formula
  margen mínimo de la línea = margen de la excepción por categoría
  margen óptimo = el del apoyo que aplique (con dinero o excepción por referencia);
                  sin apoyo, el margen de lista del producto
  precio mínimo = (costo − apoyo) / (1 − margen de la excepción)
  precio sugerido = el del margen óptimo, nunca por debajo del precio mínimo
  ```
- **Excepciones:**
  - Siempre es para un cliente (NIT), nunca para un grupo empresarial, y lleva una categoría
    que exista en el maestro de productos. No lleva proveedor ni referencia.
  - Domina como mínimo: aunque la línea tenga un apoyo o una excepción por referencia, el mínimo
    es el de la categoría y el óptimo queda el del apoyo.
  - Validador de pedidos: la línea queda lista si su margen (con el dinero del apoyo que la
    decidió, si hay uno) alcanza el mínimo de la categoría; si no, queda «No cumple las
    condiciones del apoyo» con ese mínimo. Lo que retiene por otras razones (datos incompletos,
    descuento mal montado, margen 100 %, impuesto al licor) sigue igual.
  - Entre varias para el mismo cliente y categoría gana la del nivel de cliente más específico
    y luego la de margen más bajo. Una en revisión no aplica.
  - No aplica en Actualización de listas ni en Listas principales: no hay un solo cliente.
  - Se crea desde el formulario del maestro, no por carga masiva.
- **Ejemplo:** cliente con 8 % en la categoría ASEO; un producto de ASEO con margen de lista 20 %,
  costo 3.000 y sin apoyo: precio mínimo 3.000 / 0,92 = 3.261 y precio sugerido 3.000 / 0,80 =
  3.750.
- **Desde:** 2026-12-16.

## Precio mínimo autorizado JDH {#apoyo-precio-minimo-autorizado}

- **Qué hace:** es la versión en pesos de la Excepción margen mínimo autorizado. JDH autoriza
  vender una referencia hasta un precio, sin IVA, sin dinero del proveedor.
- **Dónde aplica:** Maestro de apoyos › creación, edición y carga masiva (clase Excepción margen
  JDH, tipo Precio mínimo autorizado); Cotizador y Actualización de listas › precio mínimo de la
  línea; Validador de pedidos › margen exigido de la línea.
- **Cálculo:**
  ```formula
  precio autorizado por unidad = valor ÷ factor de empaque   (si se escribió por caja)
  margen mínimo = 1 − costo ÷ precio autorizado
  precio mínimo de la línea = precio autorizado
  precio óptimo = el de lista (margen de lista del producto)
  ```
- **Excepciones:**
  - Siempre es para una referencia (SKU) y el precio debe ser mayor que cero. La unidad del
    valor (unidad o caja) es obligatoria.
  - No lleva el margen «Excepción margen mínimo autorizado JDH»: la excepción es el precio. Son
    excluyentes (2026-12-17): un apoyo de este tipo con margen mínimo JDH se rechaza al crearlo,
    al editarlo y en la carga masiva. Para autorizar un margen se usa el tipo Margen mínimo
    autorizado.
  - Carga masiva (desde el 2026-12-17): el precio va en su propia columna, «Precio mínimo
    autorizado JDH», naranja (obligatoria con este tipo), y la fila lleva SKU JDH y Unidad
    valor. Esa columna solo se acepta con este tipo. Un archivo que trae el precio en «Valor
    apoyo» se sigue leyendo; si las dos columnas traen precios distintos, la fila falla. La
    descarga con datos escribe el precio en su columna.
  - Como no trae dinero, solo aplica si ningún apoyo con dinero cubre la línea. Entre varias
    excepciones (de margen o de precio) gana la que deja el mínimo más bajo.
  - El costo es el de la línea en el cotizador y el costo del DWH del apoyo en el validador de
    pedidos. Sin costo no se puede convertir a margen: en el cotizador queda como candidato y en
    el validador sale «no evaluable».
  - Validador de pedidos: la línea cumple si su margen alcanza el margen del precio autorizado,
    que es lo mismo que venderla al precio autorizado o más.
- **Ejemplo:** costo 3.000 y precio autorizado 3.400 por unidad: margen mínimo 1 − 3.000 / 3.400
  = 11,76 %, precio mínimo 3.400; con margen de lista 20 % el precio óptimo es 3.750. Escrito por
  caja de 12, el valor es 40.800.
- **Desde:** 2026-12-16.

## Precio apoyado sugerido y margen recompuesto {#apoyo-precio-sugerido-y-margen-recompuesto}

- **Qué hace:** muestra en el maestro a qué precio se puede vender con el apoyo y qué margen deja.
  El margen recompuesto se mide al precio al que se vende con el apoyo, nunca al precio lista.
- **Dónde aplica:** Maestro de apoyos › precio apoyado sugerido, precio apoyado mínimo, margen
  del pedido y margen recompuesto.
- **Cálculo:**
  ```formula
  precio apoyado sugerido = precio lista − apoyo
  costo neto = costo − apoyo
  margen del pedido = 1 − costo / precio apoyado sugerido
  margen recompuesto = 1 − costo neto / precio de venta con apoyo
  precio de venta con apoyo = precio apoyado mínimo si hay excepción JDH; si no, precio apoyado sugerido
  ```
- **Excepciones:**
  - En un % Margen Garantizado sin excepción JDH, el precio apoyado mínimo es el precio apoyado
    (el costo al mínimo del proveedor), y ahí el margen recompuesto es el margen garantizado.
  - Un precio apoyado sugerido de cero o menos no se muestra.
  - El maestro no redondea estos precios; el Cotizador y las listas sí (hacia arriba).
- **Ejemplo:** costo 4.920, precio lista 6.000 y 10 % sobre el precio lista: apoyo 600, precio
  apoyado sugerido 5.400 y margen recompuesto (5.400 − 4.920 + 600) / 5.400 = 20 %.
- **Desde:** 2026-11-18. Decisión de BI: el margen recompuesto se mide al precio apoyado mínimo o
  al sugerido, nunca al precio lista.

## Precio óptimo con apoyo {#apoyo-precio-optimo}

- **Qué hace:** con un apoyo que trae dinero, el precio óptimo es el precio lista al margen
  objetivo menos el apoyo: el cliente recibe exactamente el dinero del proveedor.
- **Dónde aplica:** Cotizador › precio óptimo de la línea; Actualización de listas › precio
  óptimo de cada apoyo.
- **Cálculo:**
  ```formula
  precio óptimo con apoyo = techo(costo / (1 − margen objetivo) − apoyo)
  precio óptimo = máximo(precio óptimo con apoyo, precio mínimo)
  ```
- **Excepciones:**
  - El margen objetivo es el que trae el propio apoyo, si trae uno; si no, el margen óptimo del
    producto para el cliente o la lista. En un % Margen Garantizado siempre es el del producto.
  - La Excepción margen mínimo autorizado JDH escrita dentro de un apoyo con dinero nunca es el
    margen objetivo: solo es piso.
  - Sin dinero (clase Excepción JDH) no se resta nada. Con el tipo Margen mínimo
    autorizado el margen objetivo es la propia excepción, así que el precio óptimo es el mínimo;
    con el tipo Precio mínimo autorizado el óptimo es el precio lista (ver
    [Precio mínimo y óptimo según el apoyo](apoyos-proveedores.md#apoyo-precio-minimo-y-optimo-por-caso)).
  - Se redondea hacia arriba al peso entero. Un resultado de cero o menos no da precio.
- **Ejemplo:** el de la regla [% Margen Garantizado](apoyos-proveedores.md#apoyo-margen-garantizado):
  59.440,47 − 6.749,41 = 52.691,06, precio óptimo 52.692.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2 (antes era el margen objetivo sobre
  el costo neto). Redondeo hacia arriba desde el 2026-11-25.

## Precio mínimo con apoyo {#apoyo-precio-minimo}

- **Qué hace:** el precio más bajo con el que el margen con apoyo llega al margen mínimo de la
  línea. El apoyo cambia tanto el costo que se lleva al margen como el margen mínimo que se usa.
- **Dónde aplica:** Cotizador › precio mínimo y cumplimiento de la línea; Actualización de listas
  › precio mínimo de cada apoyo.
- **Cálculo:**
  ```formula
  precio mínimo = techo((costo − apoyo) / (1 − margen mínimo))
  margen mínimo = margen mínimo autorizado JDH, si el apoyo lo trae
  margen mínimo = margen garantizado, en un % Margen Garantizado sin excepción JDH
  margen mínimo = margen objetivo − umbral de negociación, en los demás
  ```
- **Excepciones:**
  - En un % Margen Garantizado el resultado es su precio apoyado: costo / (1 − mínimo del
    proveedor).
  - Si el costo menos el apoyo no es positivo, el precio mínimo es 0.
- **Parámetro:** {{parametro:umbral_negociacion}} (Ajuste de criterios).
- **Ejemplo:** costo 10.000, apoyo 500, objetivo 20 % y umbral 1 punto: 9.500 / 0,81 =
  11.728,40, precio mínimo 11.729.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2. El % Margen Garantizado usa su
  margen como piso desde el 2026-11-23.

## Precio mínimo y óptimo según el apoyo {#apoyo-precio-minimo-y-optimo-por-caso}

- **Qué hace:** reúne en un solo lugar cómo salen el margen objetivo, el margen mínimo, el precio
  mínimo y el precio óptimo de una línea. Depende de si la línea tiene apoyo del proveedor (con
  dinero) y de si tiene una excepción de JDH (margen o precio autorizado). Es la misma cuenta del
  Cotizador y de Actualización de listas.
- **Dónde aplica:** Cotizador › margen objetivo, margen mínimo, precio mínimo y precio óptimo de
  la línea; Actualización de listas › precios de cada apoyo y de la línea.
- **Cálculo:**
  ```formula
  Reglas de todos los casos
    costo = costo efectivo de la línea (con el incremento de la familia)
    precio lista = costo / (1 − margen objetivo)
    umbral = umbral de negociación
    todos los precios se redondean hacia arriba al peso entero
    precio óptimo = máximo(precio óptimo, precio mínimo)

  1. Sin apoyo del proveedor y sin excepción JDH
    margen objetivo = margen del producto para el cliente o la lista
    margen mínimo = margen objetivo − umbral
    precio mínimo = costo / (1 − margen mínimo)
    precio óptimo = precio lista

  2. Con apoyo del proveedor (dinero A por unidad), sin excepción JDH
    margen objetivo = el que trae el apoyo; si no trae, el del producto
    margen mínimo = margen objetivo − umbral
    precio mínimo = (costo − A) / (1 − margen mínimo)
    precio óptimo = precio lista − A

  3. Con apoyo del proveedor y Excepción margen mínimo autorizado JDH (m) en el mismo apoyo
    margen objetivo = el del producto
    margen mínimo = m
    precio mínimo = (costo − A) / (1 − m)
    precio óptimo = precio lista − A

  4. % Margen Garantizado g, con mínimo del proveedor s (el propio o el general)
    A = costo × (g − s) / (1 − s)
    margen objetivo = el del producto
    margen mínimo = g; con Excepción margen mínimo autorizado JDH, esa
    precio mínimo = (costo − A) / (1 − margen mínimo) = costo / (1 − s) sin excepción JDH
    precio óptimo = precio lista − A

  5. Sin apoyo del proveedor, con Excepción margen mínimo autorizado JDH (m)
    margen objetivo = m
    margen mínimo = m
    precio mínimo = costo / (1 − m)
    precio óptimo = precio mínimo

  6. Sin apoyo del proveedor, con Precio mínimo autorizado JDH (P)
    margen objetivo = el del producto
    margen mínimo = 1 − costo / P
    precio mínimo = P
    precio óptimo = precio lista

  7. Excepción JDH por categoría (c), con o sin apoyo
    margen mínimo = c, en lugar del que daría el caso de la línea
    precio mínimo = (costo − A) / (1 − c), con A = 0 sin apoyo
    margen objetivo y precio óptimo = los del caso de la línea
  ```
- **Excepciones:**
  - Las excepciones JDH sin dinero (casos 5 y 6) solo aplican si ningún apoyo con dinero cubre la
    línea. Si hay uno, la línea toma el caso 2, 3 o 4 y la excepción queda como candidata («Hay un
    apoyo con dinero»).
  - En el caso 5 el margen objetivo es la propia excepción, así que el precio óptimo y el mínimo
    son el mismo. En el caso 6 el óptimo se queda en el precio lista.
  - En Actualización de listas se calculan los precios de cada apoyo de los clientes de la lista y
    se aplica el que deja el precio mínimo más bajo. La excepción por categoría no aplica en las
    listas.
  - Mientras se vende un lote viejo más caro, el precio óptimo no baja del precio actual (ver
    [Costos y márgenes](costos-y-margenes.md#lote-viejo-mas-caro)).
  - Un apoyo con dinero que hoy no aporta nada ($ Costo Apoyado por encima del costo, o valor
    0) es un «Apoyo sin efecto»: se lista en la línea con ese motivo y no se aplica. La línea se
    calcula como si no estuviera, así que una excepción JDH de la misma línea sí aplica.
  - Caso 6: el precio mínimo se calcula pasando el precio autorizado a margen, y puede quedar un
    peso por encima del precio autorizado (1.151 en vez de 1.150) por el redondeo. Vender al
    precio autorizado cumple.
  - Caso 4 en Actualización de listas: la línea toma el margen garantizado como margen objetivo,
    así que su precio óptimo puede salir más alto que el de la opción aplicada y el del
    Cotizador (1.196 en vez de 1.150 en el ejemplo).
  - Caso 5 en Actualización de listas: la opción de la excepción muestra el mínimo con el umbral
    de negociación descontado, el punto menos que permite el umbral global (1.163 en el
    ejemplo); la línea muestra el mínimo de la excepción (1.177).
- **Parámetro:** {{parametro:umbral_negociacion}} y {{parametro:minimo_apoyado_proveedor}}
  (Ajuste de criterios).
- **Ejemplo:** costo 1.000, margen del producto 20 % y umbral de 1 punto (precio lista 1.250):
  - caso 1: mínimo 1.000 / 0,81 = 1.235; óptimo 1.250;
  - caso 2, 10 % sobre el costo (A = 100): mínimo 900 / 0,81 = 1.112; óptimo 1.250 − 100 = 1.150;
  - caso 2, 10 % sobre el precio lista (A = 125): mínimo 875 / 0,81 = 1.081; óptimo 1.125;
  - caso 3, 10 % sobre el costo con excepción JDH de 12 %: mínimo 900 / 0,88 = 1.023; óptimo
    1.150;
  - caso 4, margen garantizado 25 % y mínimo general 13 % (A = 137,93): mínimo 1.000 / 0,87 =
    1.150; óptimo 1.250 − 137,93 = 1.113, que sube al mínimo: 1.150;
  - caso 4 con excepción JDH de 10 %: mínimo 862,07 / 0,90 = 958; óptimo 1.113;
  - caso 5, excepción de margen de 15 %: mínimo y óptimo 1.000 / 0,85 = 1.177;
  - caso 6, precio mínimo autorizado 1.150: mínimo 1.150; óptimo 1.250;
  - caso 7, categoría de 14 % sin apoyo: mínimo 1.000 / 0,86 = 1.163; óptimo 1.250.
- **Desde:** 2026-12-18. Resumen validado contra el Cotizador y Actualización de listas; cada
  caso rige desde la fecha de su propia regla. El apoyo sin efecto deja de excluir excepciones
  JDH desde el 2026-12-18 (decisión de BI).

## Margen con apoyo y sin apoyo {#apoyo-margen-con-y-sin-apoyo}

- **Qué hace:** el margen sin apoyo compara el precio con el costo; el margen con apoyo descuenta
  del costo el dinero del proveedor. Todos los cumplimientos (línea de cotización, línea de
  pedido, filas de las listas) se juzgan con el margen con apoyo.
- **Dónde aplica:** Cotizador › margen actual y nuevo; Validador de pedidos › margen con apoyo
  de la línea; Actualización de listas › margen con apoyo.
- **Cálculo:**
  ```formula
  margen sin apoyo = (precio − costo) / precio
  margen con apoyo = (precio − (costo − apoyo)) / precio
  parte del costo = apoyo / costo
  margen con apoyo en el validador = margen del pedido + parte del costo × (1 − margen del pedido)
  ```
- **Excepciones:**
  - El archivo de pedidos no trae costo: el validador lleva cada apoyo a una parte del costo y la
    aplica al margen del pedido, así la unidad del apoyo (caja o unidad) nunca choca con la del
    pedido.
  - En el validador la línea debe llegar al margen exigido: la Excepción margen mínimo autorizado
    JDH si el apoyo la trae, o el garantizado en un % Margen Garantizado, completos; si no, el
    margen del propio apoyo o el margen óptimo del producto, menos el umbral de negociación (desde
    el 2026-12-21, como en el Cotizador).
  - En el validador, salvo para los proveedores que liquidan a valor completo
    ({{proveedores_liquidacion_completa}}), solo cuenta lo que le llegó al cliente según el precio
    del pedido frente al precio negociado del apoyo. Las actividades temporales cuentan con el
    descuento de la línea. El detalle está en [Validador de pedidos](validador-pedidos.md).
  - En el validador, una cantidad pedida menor que la mínima pactada en el apoyo no cumple. En
    el Cotizador la línea solo avisa que el apoyo está condicionado.
- **Ejemplo:** el de la regla [% Margen Garantizado](apoyos-proveedores.md#apoyo-margen-garantizado):
  al precio óptimo 52.692, margen sin apoyo 1 − 48.741,19 / 52.692 = 7,50 % y margen con apoyo
  1 − 41.991,78 / 52.692 = 20,31 %.
- **Desde:** Sin fecha registrada.

## Vigencia de un apoyo {#apoyo-vigencia}

- **Qué hace:** un apoyo aplica desde su fecha de inicio hasta su fecha fin, las dos incluidas. Su
  estado (vigente, programado, vencido) se calcula con la fecha de Bogotá cada vez que se lee.
- **Dónde aplica:** Maestro de apoyos › estado y filtro por vencer; Cotizador › apoyos del día;
  Validador de pedidos › apoyos a la fecha del pedido; Actualización de listas y Listas
  principales › apoyos del día.
- **Cálculo:**
  ```formula
  vigente = (sin fecha de inicio o inicio ≤ día) y (sin fecha fin o día ≤ fin)
  por vencer = vigente y fecha fin ≤ el mismo día del mes siguiente
  ```
- **Excepciones:**
  - Fecha fin vacía, «INDEFINIDO» o «UFN» = sin fin. Fecha de inicio vacía = desde siempre.
  - El validador usa la fecha del pedido; si el archivo no la trae, la del día. Si ningún apoyo
    vigente decide la línea y hay uno que la cubriría en otra fecha, la línea queda pendiente con
    «Hay un apoyo para la línea, pero rige de … a …».
  - Dos apoyos de la misma clase, proveedor, cliente, sucursal, grupo, referencia, bodega y
    alcance no pueden estar vigentes el mismo día. Para cargar uno que cruza, el anterior se vence
    el día antes o se anula.
  - Un apoyo programado corta al anterior el día antes de empezar; la tarea corre todos los días a
    las 00:05.
  - Un apoyo con fecha fin vacía nunca está por vencer.
  - La carga masiva acepta apoyos ya vencidos (fecha fin antes de hoy): se guardan para el
    seguimiento de los apoyos que hubo. Desde el 2026-12-18 la simulación dice cuántas filas
    crean o cambian un apoyo vencido y cuáles son, y la pantalla pregunta «Estos apoyos están
    vencidos, ¿quieres subirlos igualmente?» antes de aplicar.
- **Ejemplo:** consultado el 20 de noviembre, un apoyo que termina el 20 de diciembre está por
  vencer; uno que termina el 21 de diciembre no.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2 (sin cruces de vigencia). El filtro
  por vencer y la tarea de las 00:05 rigen desde el 2026-11-20.

## A quién aplica un apoyo {#apoyo-alcance}

- **Qué hace:** un apoyo cubre una línea cuando coinciden el proveedor y todos los campos de
  alcance que trae. Un campo vacío significa «todos».
- **Dónde aplica:** Cotizador › apoyo de la línea; Validador de pedidos › apoyos de la línea;
  Actualización de listas › apoyos de los clientes de la lista.
- **Excepciones:**
  - **Cliente:** NIT, NIT y sucursal, o grupo empresarial. Un apoyo de grupo vale para todo
    cliente cuyo grupo en el maestro sea ese, también uno que entró después. Un apoyo de un solo
    NIT nunca vale para el grupo.
  - **Referencia:** vacía, cubre todo el portafolio del proveedor.
  - **Regional, unidad de negocio y canal:** se comparan con el maestro de clientes (el canal
    también con el del pedido). Mayúsculas, espacios y plurales no cuentan (RESTAURANTE cubre
    RESTAURANTES). Si el cliente no está en el maestro, un apoyo restringido por regional o unidad
    de negocio no aplica.
  - **Bodega:** en el validador debe coincidir con la del pedido. En el Cotizador y en las listas
    un apoyo de una sola bodega no se aplica: se muestra como candidato.
  - **Bodegas promocionales** (grupo 23 de SIESA): un apoyo aplica en ellas solo si lo dice; si
    no, el pedido de esa bodega va a su costo, sin apoyo.
  - **Sucursal:** en el validador el archivo no trae sucursal, así que un apoyo de sucursal no
    aplica. En el Cotizador aplica solo a una cotización por esa sucursal.
  - **En revisión:** nunca se aplica en el Cotizador ni en las listas. En el validador, si cumple,
    la línea queda pendiente con «el apoyo está pendiente de revisión».
  - **Lista de precios:** un apoyo cubre la lista si cubre al menos a uno de sus clientes activos.
  - **Carga masiva:** la llave de una fila es proveedor + cliente (NIT y sucursal, o grupo sin
    NIT) + referencia + regional + canal + unidad de negocio + bodega + fecha de inicio. La misma
    referencia puede ir en varias filas con distinta regional o canal, porque el proveedor da un
    apoyo distinto por regional (en Antioquia los costos son otros): cada fila es un apoyo. Solo
    dos filas con toda la llave igual son «Fila repetida». Si la llave ya existe, el apoyo queda
    con el valor del archivo: no se toma el mayor ni el menor. La «regional» es el C.O. del
    cliente (Antioquia, Centro, Barranquilla, Costa, Occidente, Oriente…): así se llama la columna
    desde el 2026-12-22. Un C.O., canal o unidad de negocio que ningún cliente tiene es error.
  - **Descarga de lo filtrado:** desde el 2026-12-18, el Maestro de apoyos descarga en la
    plantilla completa todos los apoyos que muestran sus filtros (todas las páginas, hasta 20.000),
    para corregirlos y volver a subirlos, con la columna ID apoyo (ver
    [Editar los apoyos con la plantilla](apoyos-proveedores.md#apoyo-edicion-masiva)).
  - **Filtros por vendedor** (desde el 2026-12-22): el Maestro de apoyos se filtra por la regional
    y el equipo del vendedor, o por un vendedor. Salen los apoyos de los clientes que hoy tiene
    asignados: por su NIT, su sucursal o su grupo empresarial. Un apoyo sin cliente no sale. Si un
    NIT tiene sucursales de varios vendedores, su apoyo sale con todos ellos.
- **Desde:** 2026-11-17. Decisión de BI: reglas de apoyos v2 (bodegas promocionales). Los apoyos
  de grupo valen para todo el grupo desde el 2026-11-20. La regional, el canal, la unidad de
  negocio y la bodega son parte de la llave de la carga masiva desde el 2026-12-16.

## Editar los apoyos con la plantilla {#apoyo-edicion-masiva}

- **Qué hace:** la plantilla de carga masiva se descarga con los apoyos vigentes y programados de
  un proveedor, se corrige en Excel y se vuelve a subir. La columna **ID apoyo** dice qué apoyo es
  cada fila, aunque cambien sus fechas.
- **Dónde aplica:** Maestro de apoyos › Carga masiva (descarga con los apoyos actuales) y descarga
  de lo filtrado.
- **Cálculo:**
  ```formula
  cambia el valor, la fecha fin u otra columna  → se actualiza el mismo apoyo
  fecha inicio más tarde que la actual          → apoyo nuevo; el anterior se vence el día antes
  fecha inicio más temprano que la actual       → se corrige el mismo apoyo
  fila sin ID apoyo                             → se busca por la llave; si no existe, se crea
  ```
- **Excepciones:**
  - Un apoyo que todavía no empieza se corrige aunque su inicio pase a una fecha posterior: no hay
    nada que vencer.
  - Si el apoyo anterior termina antes del nuevo inicio, conserva su fecha fin.
  - En una fila con ID, vaciar Fecha Inicio, Fecha Fin, un margen, C.O., Unidad Negocio, Canal o
    Bodega borra ese dato. En los demás archivos una celda vacía conserva lo guardado.
  - El ID no cambia de cliente ni de referencia, y no puede ir en dos filas: las dos cosas son
    error. Para crear otro apoyo a partir de una fila copiada se borra el ID de la copia.
  - Una fila sin ID que repite la llave de otra fila del archivo es «Fila repetida», y una del
    mismo cliente y referencia con vigencias que se cruzan con las de otra fila es «Se cruza con
    la fila N». Ninguna de las dos se carga: el archivo no crea apoyos dobles.
  - Un apoyo de grupo empresarial sigue siendo del grupo cuando se renueva, y uno en revisión
    sigue en revisión.
  - Quitar una fila del archivo no vence el apoyo, salvo que se active «Vencer los apoyos que ya
    no vienen».
- **Ejemplo:** un apoyo de $3.000 por caja vigente desde el 1 de julio, sin fin. En la plantilla se
  cambia el inicio al 1 de noviembre y el valor a $2.800: el de $3.000 queda vencido el 31 de
  octubre y desde el 1 de noviembre rige el de $2.800.
- **Desde:** 2026-12-22. Decisión de BI. Antes, cambiar la fecha de inicio salía como error por
  cruce de vigencias.

## Apoyo global y su confirmación {#apoyo-global}

- **Qué hace:** un apoyo sin cliente (sin NIT ni grupo empresarial) o sin referencia (sin SKU ni
  categoría) es **global**: cubre a todos los clientes de su regional, canal o unidad de negocio
  (o a todos), o todo el portafolio del proveedor. Para no crear uno por error, el maestro pide
  confirmarlo antes de guardarlo, en el formulario y en la carga masiva.
- **Dónde aplica:** Maestro de apoyos › nuevo apoyo, edición, apoyo por grupo empresarial y carga
  masiva; Maestro de apoyos › chip de alcance y filtro de alcance.
- **Cálculo:**
  ```formula
  global = sin NIT y sin grupo empresarial, o sin SKU y sin categoría
  alcance de cliente = sucursal, cliente, grupo empresarial, regional, unidad de negocio, canal o global (todos)
  alcance de producto = referencia, categoría o todo el portafolio
  ```
- **Excepciones:**
  - Formulario: un apoyo global se guarda solo si la persona confirma en la ventana que muestra
    a quién y a qué aplica. Sin confirmar, no se guarda nada.
  - Edición: solo pide confirmación si el cambio vuelve global un apoyo que no lo era (se borró el
    NIT o el SKU). Un apoyo que ya era global se edita sin preguntar.
  - Carga masiva: la simulación cuenta y lista las filas que crean un apoyo global. Para cargar
    el archivo hay que confirmarlas; sin confirmar, el archivo no se carga aunque no tenga errores.
    Una fila que actualiza un apoyo existente no pregunta: su llave ya traía el cliente y la
    referencia.
  - Cada apoyo lleva una etiqueta con su alcance: «Global: todos los clientes», «Regional
    ANTIOQUIA», «Canal RESTAURANTES», «Cliente 901555778», «Todo el portafolio del proveedor»,
    etc. Un apoyo sin cliente con regional y canal muestra los dos.
  - El filtro de alcance trae los apoyos que no pertenecen a un cliente (regional, unidad de
    negocio, canal o global) o solo los globales, para auditarlos. Un apoyo sin cliente aparece en
    cada dimensión que tiene.
  - La Excepción JDH por categoría siempre lleva NIT y categoría: no es global.
- **Ejemplo:** el 2026-12-16 se creó un Apoyo táctico de 32,82 % sobre el costo para la referencia
  10360 con la regional ANTIOQUIA y sin NIT, por un error de digitación. Como apoyo global le dio
  el 32,82 % a cualquier cliente de Antioquia, entre ellos BELISARIO MEDELLIN SAS, que no lo tenía.
  Con esta regla el formulario habría avisado «Apoyo global, sin cliente: aplica a todos los
  clientes de Regional ANTIOQUIA» antes de guardarlo.
- **Desde:** 2026-12-18. Decisión de BI, después del apoyo de la referencia 10360.

## Auditoría de un apoyo {#apoyo-auditoria}

- **Qué hace:** cada apoyo muestra quién lo creó y cuándo, y quién lo cambió por última vez y
  cuándo, con el nombre del usuario de la plataforma y su correo.
- **Dónde aplica:** Maestro de apoyos › detalle del apoyo y tabla.
- **Excepciones:**
  - La hora es la del momento en que se guardó. El origen (manual, carga masiva, aprobación de una
    solicitud) y el archivo de la carga salen con el registro.
  - Si el correo no es de un usuario de la plataforma (una importación o una tarea programada),
    se muestra solo el correo.
- **Desde:** 2026-12-18. Decisión de BI.

## Jerarquía por cliente {#apoyo-jerarquia-cliente}

- **Qué hace:** entre los apoyos que cubren una línea, el nivel de cliente más específico deja
  fuera a los demás: NIT-sucursal gana sobre NIT y NIT gana sobre grupo empresarial.
- **Dónde aplica:** Cotizador › apoyo de la línea y candidatos; Validador de pedidos › apoyos de
  la línea.
- **Cálculo:**
  ```formula
  nivel: NIT-sucursal > NIT > grupo empresarial
  ```
- **Excepciones:**
  - Los apoyos sin cliente (por canal, regional, unidad de negocio o para todos) no entran en la
    jerarquía: siempre siguen compitiendo.
  - En el Cotizador el apoyo que queda fuera se lista como candidato con «Hay un apoyo más
    específico».
- **Ejemplo:** una referencia con un apoyo del grupo y otro del NIT del cliente: se usa el del
  NIT y el del grupo queda fuera.
  - **Apoyos dobles** (desde el 2026-12-22): el Maestro de apoyos avisa cuando un cliente tiene la
    misma referencia del mismo proveedor apoyada en dos niveles a la vez (grupo empresarial y NIT,
    o NIT y sucursal), con vigencias que coinciden algún día de hoy en adelante. Dice cuáles son y
    en qué nivel está cada uno, y se pueden filtrar. Solo informa: sigue ganando el más
    específico.
- **Desde:** 2026-11-24.

## Qué apoyo gana cuando hay varios {#apoyo-prioridad}

- **Qué hace:** los apoyos no se suman: cada línea se precia o se juzga con uno solo. Cuál, depende
  del módulo.
- **Dónde aplica:** Cotizador › apoyo aplicado; Validador de pedidos › apoyo que decide la línea;
  Actualización de listas › apoyo aplicado.
- **Excepciones:**
  - **Cotizador:** gana el que trae más dinero por unidad de costo; en empate, el que dura más (sin
    fecha fin cuenta como el que más). Una Excepción JDH solo aplica si ningún apoyo con
    dinero cubre la línea. Los demás se listan con el motivo («Otro apoyo trae más dinero», «Hay
    un apoyo con dinero»). Un apoyo que hoy aporta $0 no cuenta como apoyo con dinero: se lista
    como «Apoyo sin efecto» (desde el 2026-12-18).
  - **Actualización de listas:** se listan todos los apoyos de los clientes
    de la lista con su precio mínimo y su precio óptimo, y se aplica el que deja el precio mínimo
    más bajo. En empate, el de precio óptimo más bajo, luego el que trae más dinero y luego el
    que dura más.
  - **Listas principales:** no aplican apoyos desde el 2026-12-15 (ver
    [Listas principales](listas-principales.md#listas-sin-apoyos)).
  - **Validador de pedidos:** se revisan todos los que cubren la línea. La libera cualquier apoyo
    vigente, no en revisión y con efecto que haga cumplir el margen; si varios cumplen, decide el
    que más pasa del margen exigido. Un apoyo sin efecto (aporta 0) nunca libera una línea.
- **Desde:** Sin fecha registrada.

## Actividades descuento temporal {#apoyo-actividad-temporal}

- **Qué hace:** son promociones con nombre que SIESA monta como descuento a pie de factura. Por
  eso, en el validador solo cuentan con el descuento que trae la línea del pedido, para cualquier
  proveedor.
- **Dónde aplica:** Maestro de apoyos › clase Actividad descuento temporal; Validador de pedidos ›
  margen con apoyo de la línea.
- **Cálculo:**
  ```formula
  descuento sobre el precio neto = descuento de la línea / (1 − descuento de la línea)
  apoyo que se reconoce = mínimo(apoyo sobre el precio neto, máximo(0, descuento sobre el precio neto))
  ```
- **Excepciones:**
  - Solo se crean con % Apoyo en Costo, % Apoyo en Precio Lista, $ Apoyo en Costo o $ Apoyo en
    Precio Lista.
  - También los proveedores que liquidan a valor completo ({{proveedores_liquidacion_completa}})
    pasan por esta regla con sus actividades temporales. El tope en el margen óptimo solo aplica a
    los demás proveedores.
  - Una línea sin descuento no recibe nada: sale como «Apoyo sin efecto: el pedido no trae el
    descuento de la actividad temporal».
  - El detalle de cómo el validador reconoce los apoyos está en
    [Validador de pedidos](validador-pedidos.md).
- **Ejemplo:** actividad de 1.000 sobre un precio bruto de 10.000. Un pedido con 6 % de descuento
  reconoce 600; con 12 %, los 1.000 completos; sin descuento, nada.
- **Desde:** 2026-12-14. Decisión de BI: las actividades temporales se reconocen solo por el
  descuento que trae la línea, porque SIESA las lleva a pie de factura.
