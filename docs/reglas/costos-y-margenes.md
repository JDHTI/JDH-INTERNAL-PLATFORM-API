---
titulo: Costos y márgenes
resumen: Cómo se calcula el costo de una referencia, qué margen objetivo le toca a cada cliente o lista y cómo salen de ahí el precio mínimo y el óptimo.
modulos: [cotizador, actualizacion-listas, listas-principales, validador-pedidos, apoyos]
orden: 10
---

Reglas de costo y margen que comparten el Cotizador, Actualización de listas, Listas principales,
el Maestro de apoyos y el Validador de pedidos. Los apoyos de proveedores cambian varias de estas
cuentas; sus reglas están en [Apoyos de proveedores](apoyos-proveedores.md).

## Costo efectivo de una referencia {#costo-efectivo}

- **Qué hace:** toma como costo de la referencia el mayor entre tres valores: la cotización
  vigente del proveedor, el costo promedio de inventario de la bodega que corresponde y el costo
  nuevo de un alza pendiente. Ese mayor se redondea hacia arriba al peso y se le suma el
  incremento de costo de la familia de la lista.
- **Dónde aplica:** Cotizador › líneas de la cotización; Actualización de listas › líneas de la
  lista; Listas principales › tablero; Maestro de apoyos › costo del apoyo.
- **Cálculo:**
  ```formula
  costo = techo(máximo(cotización del proveedor, costo de inventario, alza pendiente)) × (1 + incremento de costo de la familia)
  cotización del proveedor = redondeo(redondeo(costo bruto) × (1 + ICUI %) + IBUA)
  ```
- **Excepciones:**
  - Empate entre fuentes: gana la cotización del proveedor (lo que cobra hoy), luego el
    inventario. El alza pendiente solo gana si es estrictamente mayor.
  - Alza pendiente: es el costo nuevo de la última alza de la referencia en el historial del
    maestro de productos cuando SIESA todavía no la tiene (sin fecha de actualización en el
    sistema).
  - Un costo de 1 peso o menos (bodegas de obsoletos) nunca cuenta.
  - Una cotización mayor que 3 veces la mediana del último costo de las instalaciones de la
    referencia es un error de captura en SIESA (por ejemplo, el precio de la caja cargado como
    unidad): no se usa, se muestra aparte y la línea avisa «cotización descartada».
  - Solo dan costo de inventario las bodegas con existencia. Si ninguna bodega tiene existencia,
    se conserva su último costo promedio para que la línea no quede sin costo.
  - Si alguna bodega tiene existencia pero su costo es de 1 peso o menos, no hay costo de
    inventario y el costo sale de la cotización del proveedor. Las bodegas sin existencia nunca
    lo reemplazan. Ejemplo: la 11772 tiene 1 unidad en BTA9 a $0,75 y OCC1 y OCC14 en cero con
    $251.946; el costo es la cotización, $11.372.
  - Sin ningún valor utilizable la línea queda «sin costo» y la regla no la puede evaluar.
- **Ejemplo:** cotización 10.250,40, inventario 10.180 y sin alza pendiente. Gana la cotización:
  techo 10.251. Con un incremento de 0,4 % el costo queda en 10.292,00.
- **Desde:** Sin fecha registrada. Las bodegas sin existencia dejan de dar costo el 2026-11-19,
  y dejan de reemplazar a una bodega con existencia y costo de 1 peso el 2026-12-15.

## Bodegas de las que sale el costo {#bodegas-del-costo}

- **Qué hace:** define de qué bodegas se lee el costo de inventario según la lista o el C.O.
- **Dónde aplica:** Cotizador › C.O. del costo; Actualización de listas › C.O. del costo;
  Listas principales › tablero; Maestro de apoyos › costo del apoyo.
- **Excepciones:**
  - Lista con bodegas propias: 001, 1M y 10X en MDE1; 002, 10T y 10R en OCC1; 003, 10U y 10S en
    BTA9; 004 y 11N en CTG1; 005 y 10N en BGA1; 009 y 1DR en BAQ1; 35P en URA6.
  - Las referencias de línea congelados y refrigerados leen el cuarto frío de esa lista (MDE3,
    OCC16, BTA8, CTG15, BAQ2). Oriente (BGA1) y Market (URA6) no tienen cuarto frío aparte.
  - Lista 1 y cotización Nacional: el mayor costo entre las 17 bodegas principales (MDE1, MDE3,
    MDE4, OCC1, OCC16, OCC14, BTA9, BTA8, BTA20, CTG1, CTG15, CTG14, BGA1, BGA11, BAQ1, BAQ2,
    BAQ10).
  - Una lista sin bodegas propias usa las del C.O. del costo. Un C.O. sin bodegas definidas
    (Urabá, Valledupar, Yumbo, Market…) toma el mayor de las 17 bodegas principales.
  - Si en un C.O. se marcan grupos de bodegas (principales, solicitudes puntuales,
    promocionales), el costo sale solo de esas, aunque la lista tenga bodegas propias.
- **Desde:** Sin fecha registrada. Las bodegas elegidas dentro de un C.O. existen desde el
  2026-11-20.

## Incremento de costo por familia de lista {#incremento-costo-familia}

- **Qué hace:** sube el costo según la familia de la lista: Generales, Market o Mayoristas. En 0
  queda el costo estándar.
- **Dónde aplica:** Cotizador › líneas de la cotización; Actualización de listas › líneas de la
  lista; Listas principales › tablero; Maestro de apoyos › costo del apoyo.
- **Cálculo:**
  ```formula
  costo con incremento = costo redondeado × (1 + incremento de la familia)
  ```
- **Excepciones:**
  - Familias: Generales son las listas 1, 001, 002, 003, 004, 005 y 009; Mayoristas, 1M, 10T,
    10U, 11N, 1DR y 10N, más las listas Salsamentarias 10X, 10R y 10S; Market es la 35P.
  - Una lista fuera de esas familias toma la familia del margen de su canal: Mayoristas si el
    canal usa el margen Mayoristas, Market si usa el de Market y Generales en los demás casos.
  - En el Cotizador y el Maestro de apoyos, un cliente con margen Mayoristas se costea como
    Mayoristas sea cual sea su lista. Actualización de listas y Listas principales siguen con la
    familia de la lista.
- **Parámetro:** Generales {{parametro:incremento_costo_generales}}, Market
  {{parametro:incremento_costo_market}} y Mayoristas {{parametro:incremento_costo_mayoristas}}
  (Ajuste de criterios).
- **Ejemplo:** un costo de 8.000 en la lista 002 con un incremento de 0,4 % queda en 8.032; en la
  lista 10T, con incremento 0, sigue en 8.000.
- **Desde:** 2026-11-27. Decisión de BI: el valor se fija como incremento (0 es el costo estándar)
  y los clientes con margen Mayoristas se costean como Mayoristas. BI lo ajusta en Ajuste de
  criterios desde el 2026-11-25, y Salsamentarias dejó de ser familia ese mismo día.

## Costo más alto entre centros de operación {#costo-mas-alto-entre-co}

- **Qué hace:** cuando una cotización o una actualización se costea desde varios C.O., cada
  referencia se queda con el costo del C.O. más costoso, y la línea dice cuál fue.
- **Dónde aplica:** Cotizador › C.O. del costo y comparación de C.O.; Actualización de listas ›
  C.O. del costo.
- **Cálculo:**
  ```formula
  costo de la referencia = máximo(costo efectivo en cada C.O. elegido)
  C.O. más costoso de la cotización = el de mayor suma de costos unitarios sobre las referencias con costo en todos los C.O.
  ```
- **Excepciones:**
  - Solo aplica a listas sin bodegas propias, o cuando se marcaron bodegas dentro de los C.O.
    Una lista con bodegas propias se costea con ellas, sea cual sea el C.O.
  - Un cliente que factura desde varios C.O. y cuya lista no tiene bodegas propias arranca en
    Nacional: el mayor costo de las 17 bodegas principales, referencia por referencia.
  - Un C.O. sin existencia de la referencia no compite con su costo de inventario si otro C.O. sí
    tiene; sí compite con la cotización del proveedor, que no depende de la bodega.
  - Un empate va al primer C.O. por código.
  - La comparación de C.O. no da resultado si empatan, si no hay referencias con costo en todos
    o si la lista tiene bodegas propias.
- **Ejemplo:** C.O. 001 y 003 marcados. La referencia cuesta 5.120 en el 001 y 5.180 en el 003: la
  línea toma 5.180 y dice «C.O. 003».
- **Desde:** Sin fecha registrada. La regla de existencia entre C.O. rige desde el 2026-11-19.

## Sucursal del proveedor por C.O. {#sucursal-proveedor-por-co}

- **Qué hace:** algunos proveedores tienen en SIESA una lista de precios por sucursal y SIESA no
  dice a qué C.O. va cada una. Una regla de BI dice qué sucursal del proveedor cotiza para cada
  C.O.
- **Dónde aplica:** Cotizador, Actualización de listas, Listas principales y Maestro de apoyos ›
  cotización del proveedor dentro del costo efectivo.
- **Cálculo:**
  ```formula
  cotización del proveedor = la de la sucursal del C.O.; si no la tiene, la de la sucursal general; si tampoco, la mayor de las demás
  ```
- **Excepciones:**
  - El C.O. que cuenta es el de la lista cuando tiene bodegas propias (001, 1M y 10X son el 001;
    003, 10U y 10S, el 003), el C.O. que factura o el C.O. donde se marcaron bodegas.
  - Nacional, la lista 1 y Market no tienen C.O.: no aplica regla y se toma la mayor cotización.
  - Un proveedor sin regla, o con la regla desactivada, toma la mayor cotización vigente.
  - Después, como siempre, la cotización compite con el inventario y el alza pendiente.
- **Parámetro:** {{sucursales_proveedor}} (Ajuste de criterios).
- **Ejemplo:** Team Foods cotiza Antioquia desde la sucursal 002. En la lista 001 sus referencias
  toman la cotización de la 002; si una no está ahí, la de la 001.
- **Desde:** 2026-11-25. Decisión de BI: la sucursal por C.O. se configura en Ajuste de criterios;
  antes Lactalis estaba fijo en el sistema para Centro.

## Margen objetivo según el cliente {#margen-objetivo-por-canal}

- **Qué hace:** elige cuál de los márgenes del producto (Food Service, Mayoristas, Masivo Food o
  Market Apartadó) es el margen objetivo de un cliente. Se revisa en este orden y gana la primera
  condición que se cumple:
  1. Factura desde el C.O. 200 (JDH Market Apartadó): margen Market Apartadó.
  2. Canal Mayoristas y distribuidores o Subdistribuidor: margen Mayoristas, también cuando su
     vendedor es de MASIVO FOOD.
  3. Su vendedor actual en el maestro de clientes es de un equipo MASIVO FOOD: margen Masivo Food.
  4. Canal Salsamentarias: margen Mayoristas.
  5. Cualquier otro canal, o sin cliente: margen Food Service.
- **Dónde aplica:** Cotizador › margen objetivo de la línea; Validador de pedidos › margen de
  referencia de la línea; Maestro de apoyos › margen objetivo del apoyo.
- **Excepciones:**
  - Con varias sucursales decide la mayoría de las activas (o de todas, si ninguna lo está):
    canal, C.O. y equipo del vendedor.
  - Cotizador, NIT completo con sucursales de canales distintos: no decide la mayoría sino el
    canal más alto, desde el 2026-12-24 (ver
    [Cliente, sucursales y lista](cotizador.md#cotizador-cliente-y-sucursales)). El Validador de
    pedidos y el Maestro de apoyos siguen con la mayoría.
  - Si el producto no tiene margen Masivo Food o Market, se usa su margen Food Service. Mayoristas
    nunca toma otro.
  - El C.O. 201 (Market Valledupar) no lleva margen Market.
  - Salsamentarias no entra en la regla del vendedor MASIVO FOOD: su cliente con vendedor
    MASIVO FOOD sigue con el margen Masivo Food.
  - Validador de pedidos: si el cliente tiene margen Food Service o Mayoristas, el canal escrito
    en la línea del pedido manda sobre el de la mayoría. Si tiene margen Masivo Food y la línea
    trae canal Mayoristas o Subdistribuidor, toma Mayoristas. Un cliente que no está en el
    maestro se decide solo por el canal.
  - Cuando un apoyo aplica y trae su propio margen, manda el del apoyo (ver
    [Apoyos de proveedores](apoyos-proveedores.md)).
- **Ejemplo:** un cliente del canal Subdistribuidor atendido por un vendedor de MASIVO FOOD
  usa el margen Mayoristas; un cliente de otro canal (no mayorista) con el mismo vendedor usa
  Masivo Food.
- **Desde:** 2026-12-14. Decisión de BI: un cliente Mayorista o Subdistribuidor con vendedor
  MASIVO FOOD usa el margen Mayoristas (antes tomaba Masivo Food). El orden por unidad de negocio
  rige desde el 2026-11-17 y el margen Salsamentarias se eliminó el 2026-11-23.

## Margen objetivo de una lista {#margen-objetivo-de-lista}

- **Qué hace:** en una actualización de lista el margen objetivo sale de la familia de la lista,
  no del canal de cada cliente.
- **Dónde aplica:** Actualización de listas › líneas de la lista; Listas principales › tablero.
- **Excepciones:**
  - Generales (1, 001, 002, 003, 004, 005, 009): margen Food Service.
  - Mayoristas (1M, 10T, 10U, 11N, 1DR, 10N y las Salsamentarias 10X, 10R, 10S): margen
    Mayoristas.
  - Market (35P): margen Market Apartadó.
  - Una lista fuera de esas familias toma el margen del canal mayoritario de sus sucursales
    activas y su C.O. (sin vendedor). Una lista sin clientes usa el margen Food Service.
- **Ejemplo:** la lista 1DR se precia con el margen Mayoristas aunque la mayoría de sus clientes
  sean de un canal Food Service.
- **Desde:** 2026-11-26. Decisión de BI: con el margen del canal, 1.564 de las 1.644 filas de la
  1DR salían bajo el mínimo.

## Margen mínimo {#margen-minimo}

- **Qué hace:** fija hasta dónde puede bajar el margen de un precio nuevo y seguir cumpliendo:
  el margen objetivo menos el umbral de negociación. Exactamente en el mínimo todavía cumple.
- **Dónde aplica:** Cotizador › cumplimiento de la línea y alerta bajo objetivo; Actualización
  de listas › líneas de la lista; Listas principales › tablero.
- **Cálculo:**
  ```formula
  margen mínimo = margen objetivo − umbral de negociación
  ```
- **Excepciones:**
  - Una línea cumple cuando su margen con apoyo alcanza el margen mínimo. Si no hay costo queda
    «sin costo»; si el producto no tiene margen para el cliente y ningún apoyo trae uno, «sin
    objetivo».
  - Con un apoyo que trae margen mínimo autorizado por JDH, o con un % Margen Garantizado, el
    mínimo de la línea es el del apoyo (ver [Apoyos de proveedores](apoyos-proveedores.md)).
  - El Validador de pedidos no usa este umbral: tiene uno propio, fijo en la configuración del
    sistema (4 puntos hoy), que no está en Ajuste de criterios.
  - Cada cotización guarda el umbral con el que se armó y lo cambia al refrescarse.
- **Parámetro:** {{parametro:umbral_negociacion}} (Ajuste de criterios).
- **Ejemplo:** con margen objetivo de 20 % y un umbral de 1 punto, el margen mínimo es 19 %.
- **Desde:** 2026-11-25. Decisión de BI: el umbral se ajusta en Ajuste de criterios.

## Margen con apoyo y margen sin apoyo {#margen-con-y-sin-apoyo}

- **Qué hace:** el margen sin apoyo compara el precio con el costo. El margen con apoyo descuenta
  del costo el dinero que pone el proveedor por unidad. El cumplimiento y la alerta bajo objetivo
  se juzgan con el margen con apoyo.
- **Dónde aplica:** Cotizador › margen actual y margen nuevo; Actualización de listas › líneas de
  la lista; Listas principales › tablero.
- **Cálculo:**
  ```formula
  margen sin apoyo = (precio − costo) / precio
  margen con apoyo = (precio − (costo − apoyo por unidad)) / precio
  apoyo por unidad = participación del apoyo sobre el costo × costo
  ```
- **Excepciones:**
  - Sin precio mayor que cero o sin costo no hay margen.
  - Cuánto dinero trae cada apoyo y cuál se aplica está en
    [Apoyos de proveedores](apoyos-proveedores.md).
- **Ejemplo:** precio 12.000, costo 10.000 y apoyo de 500 por unidad: margen sin apoyo 16,67 % y
  margen con apoyo 20,83 %.
- **Desde:** Sin fecha registrada.

## Precio mínimo {#precio-minimo}

- **Qué hace:** es el precio más bajo, en pesos enteros, con el que el margen con apoyo llega al
  margen mínimo.
- **Dónde aplica:** Cotizador › precio mínimo de la línea; Actualización de listas › precio
  mínimo; Listas principales › tablero.
- **Cálculo:**
  ```formula
  precio mínimo = techo((costo − apoyo por unidad) / (1 − margen mínimo))
  ```
- **Excepciones:**
  - Se redondea siempre hacia arriba al peso entero.
  - Si el costo menos el apoyo no es positivo, el precio mínimo es 0.
  - Un % Margen Garantizado sin margen mínimo del proveedor no tiene precio mínimo: el proveedor
    cubre cualquier precio hasta su margen.
- **Ejemplo:** costo 10.000, sin apoyo y margen mínimo 19 %: 10.000 / 0,81 = 12.345,68, precio
  mínimo 12.346. Con un apoyo de 500: 9.500 / 0,81 = 11.728,40, precio mínimo 11.729.
- **Desde:** Sin fecha registrada.

## Precio óptimo {#precio-optimo}

- **Qué hace:** sugiere el precio al margen objetivo. Sin apoyo es el precio lista; con un apoyo
  que trae dinero es el precio lista menos ese dinero (precio apoyado sugerido).
- **Dónde aplica:** Cotizador › precio óptimo de la línea; Actualización de listas › precio
  óptimo; Listas principales › tablero.
- **Cálculo:**
  ```formula
  precio lista = costo / (1 − margen objetivo)
  precio óptimo sin apoyo = techo(precio lista)
  precio óptimo con apoyo = techo(precio lista − apoyo por unidad)
  precio óptimo = máximo(precio óptimo, precio mínimo)
  ```
- **Excepciones:**
  - Se redondea siempre hacia arriba al peso entero, en todas las familias, para que el margen
    nunca quede una centésima bajo el pedido.
  - Un % Margen Garantizado sin margen mínimo del proveedor deja el precio lista: el proveedor
    completa el margen a cualquier precio.
  - Mientras se vende un lote viejo más caro, el precio óptimo no baja del precio actual (ver
    la regla siguiente).
  - Llevar líneas a un margen dado usa la misma cuenta con ese margen y nunca queda bajo el
    precio mínimo si el margen pedido cumple.
- **Ejemplo:** costo 10.000 y margen objetivo 20 %: precio lista 12.500. Con un apoyo de 500 el
  precio óptimo es 12.000; con margen mínimo 19 % el mínimo es 11.729, así que se queda en 12.000.
- **Desde:** 2026-11-25. Decisión de BI: el precio que sale de un margen se redondea siempre hacia
  arriba (antes iba al peso más cercano en Generales y Mayoristas). El precio apoyado sugerido
  rige desde el 2026-11-17.

## El precio baja una sola vez con un lote viejo más caro {#lote-viejo-mas-caro}

- **Qué hace:** cuando un proveedor baja su precio, el costo promedio del inventario baja poco a
  poco mientras se vende el lote viejo. Mientras el inventario esté más de 2 % por encima de la
  cotización, el precio óptimo no baja del precio actual; baja una sola vez cuando el inventario
  se acerca a la cotización.
- **Dónde aplica:** Cotizador › precio óptimo; Actualización de listas › precio óptimo; Listas
  principales › tablero.
- **Cálculo:**
  ```formula
  se retiene si costo de inventario > cotización del proveedor × (1 + 2 %) y precio óptimo < precio actual
  ```
- **Excepciones:**
  - Se comparan los costos sin el incremento de la familia.
  - Una subida no se retiene, y el precio mínimo sigue saliendo del costo vigente.
  - Sin costo de inventario o sin cotización, o con un costo de 1 peso o menos, no hay lote que
    esperar.
  - El 2 % está fijo en la configuración del sistema, no en Ajuste de criterios.
- **Ejemplo:** la referencia 1642 se compraba a 5.088 y desde agosto a 2.700. Con el inventario
  en 3.067 (más de 2.754) la lista 003 conserva su precio; baja cuando el inventario llega a
  2.754 o menos.
- **Desde:** 2026-12-09. Decisión de BI (2026-12-04): no bajar precios paso a paso. Desde el
  2026-12-09 solo se compara el inventario con la cotización; antes también se comparaba con la
  última alza.
