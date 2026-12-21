---
titulo: Ajuste de criterios
resumen: Los valores que BI cambia sin desplegar (incrementos de costo, umbrales, mínimo apoyado, sucursal del proveedor por C.O. y proveedores que liquidan el apoyo completo), dónde mueven las cifras y quién los cambia.
modulos: [ajuste-costos]
orden: 80
---

Ajuste de criterios guarda los valores de las reglas de BI que cambian sin desplegar. Cada regla
de abajo dice qué mueve y en qué pantalla. Los valores que se ven aquí son los vigentes. Las
fórmulas completas están en [Costos y márgenes](costos-y-margenes.md),
[Apoyos de proveedores](apoyos-proveedores.md), [Validador de pedidos](validador-pedidos.md) y
[Listas principales](listas-principales.md).

## Incremento de costo: Food Service {#ajuste-incremento-generales}

- **Qué hace:** sube el costo de las listas Food Service (las que antes se llamaban Generales)
  en este porcentaje. En 0 queda el costo estándar. Desde el 2026-12-18 la plataforma muestra
  esta familia como «Food Service», por su margen; las listas y el cálculo no cambian.
- **Dónde aplica:** Cotizador › costo de la línea; Actualización de listas y Listas principales ›
  costo de las listas Generales; Maestro de apoyos › costo del apoyo; Alzas de proveedor y
  Acumulado de alzas › comunicado de alzas, cuando se pide sumar el incremento; Ajuste de criterios
  de Abastecimiento › lo muestra sin poder cambiarlo.
- **Cálculo:**
  ```formula
  costo con incremento = costo redondeado × (1 + incremento de Generales)
  ```
- **Excepciones:**
  - Generales son las listas 1, 001, 002, 003, 004, 005 y 009. Una lista fuera de las familias
    toma la familia del margen de su canal (ver
    [Incremento de costo por familia de lista](costos-y-margenes.md#incremento-costo-familia)).
  - Un apoyo para todos los clientes se costea con la lista 1, así que lleva este incremento.
  - En el comunicado de alzas el incremento solo entra si quien lo descarga lo pide; si no, el
    precio nuevo es el que guarda el histórico.
  - No lo usan el Validador de pedidos ni la Liquidación de apoyos.
- **Parámetro:** {{parametro:incremento_costo_generales}} (Ajuste de criterios). Por defecto
  0,4 %; acepta de 0 % a 10 %.
- **Ejemplo:** un costo de 8.000 en la lista 002 con un incremento de 0,4 % queda en 8.032.
- **Desde:** 2026-11-25, cuando BI empezó a ajustarlo aquí. Desde el 2026-11-27 (decisión de BI)
  se escribe como incremento: 0 es el costo estándar; antes era un factor (1,004) que no podía
  bajar de 1. Los comunicados de alzas lo pueden sumar desde el 2026-12-09.

## Incremento de costo: Market {#ajuste-incremento-market}

- **Qué hace:** sube el costo de la lista Market en este porcentaje. En 0 queda el costo estándar.
- **Dónde aplica:** Cotizador › costo de la línea; Actualización de listas y Listas principales ›
  costo de la lista 35P; Maestro de apoyos › costo del apoyo.
- **Cálculo:**
  ```formula
  costo con incremento = costo redondeado × (1 + incremento de Market)
  ```
- **Excepciones:**
  - Market es la lista 35P. Una lista fuera de las familias cuyo canal usa el margen Market toma
    este incremento.
  - No lo usan el Validador de pedidos ni la Liquidación de apoyos.
- **Parámetro:** {{parametro:incremento_costo_market}} (Ajuste de criterios). Por defecto 0,4 %;
  acepta de 0 % a 10 %.
- **Desde:** 2026-11-25. Se escribe como incremento desde el 2026-11-27 (decisión de BI).

## Incremento de costo: Mayoristas {#ajuste-incremento-mayoristas}

- **Qué hace:** sube el costo de las listas Mayoristas y de los clientes con margen Mayoristas en
  este porcentaje. En 0 queda el costo estándar.
- **Dónde aplica:** Cotizador › costo de la línea; Actualización de listas y Listas principales ›
  costo de las listas Mayoristas; Maestro de apoyos › costo del apoyo.
- **Cálculo:**
  ```formula
  costo con incremento = costo redondeado × (1 + incremento de Mayoristas)
  ```
- **Excepciones:**
  - Mayoristas son las listas 1M, 10T, 10U, 11N, 1DR y 10N, más las Salsamentarias 10X, 10R y
    10S.
  - En el Cotizador y el Maestro de apoyos, un cliente con margen Mayoristas se costea con este
    incremento aunque su lista sea General. Actualización de listas y Listas principales siguen
    con la familia de la lista.
  - No lo usan el Validador de pedidos ni la Liquidación de apoyos.
- **Parámetro:** {{parametro:incremento_costo_mayoristas}} (Ajuste de criterios). Por defecto 0 %
  (costo estándar); acepta de 0 % a 10 %.
- **Desde:** 2026-11-27. Decisión de BI: se escribe como incremento y los clientes con margen
  Mayoristas se costean como Mayoristas. Salsamentarias dejó de ser familia el 2026-11-25.

## Umbral de negociación {#ajuste-umbral-negociacion}

- **Qué hace:** fija cuántos puntos por debajo del margen objetivo puede quedar un precio y seguir
  cumpliendo, sin alerta.
- **Dónde aplica:** Cotizador › margen mínimo, precio mínimo, cumplimiento y alerta bajo objetivo;
  Actualización de listas y Listas principales › margen mínimo y precio mínimo; Validador de
  pedidos › cumplimiento de cada línea (desde el 2026-12-21).
- **Cálculo:**
  ```formula
  margen mínimo = margen objetivo − umbral de negociación
  ```
- **Excepciones:**
  - Cada cotización guarda el umbral con el que se armó y lo cambia al refrescarse.
  - Con una Excepción margen mínimo autorizado JDH o un % Margen Garantizado, el mínimo de la línea
    es el del apoyo y este umbral no cuenta.
  - En el Validador de pedidos una línea cuyo margen con apoyo más este umbral alcanza su
    objetivo queda lista de inmediato (desde el 2026-12-21). Los 4 puntos de «línea muy por debajo
    de su objetivo» y el umbral de cada archivo son otras reglas y no cambian.
- **Parámetro:** {{parametro:umbral_negociacion}} (Ajuste de criterios). Mientras BI no lo fija,
  vale lo que diga la configuración del servidor (1 punto); acepta de 0 a 10 puntos.
- **Ejemplo:** con margen objetivo de 20 % y un umbral de 1 punto, el margen mínimo es 19 %.
- **Desde:** 2026-11-25. Decisión de BI: el umbral se ajusta en Ajuste de criterios.

## Mínimo apoyado por proveedor {#ajuste-minimo-apoyado-proveedor}

- **Qué hace:** es el margen mínimo del proveedor de todo % Margen Garantizado que no trae el suyo.
  Fija el precio apoyado y cuánto paga el proveedor por unidad.
- **Dónde aplica:** Cotizador › precio mínimo y óptimo de la línea; Validador de pedidos › margen
  con apoyo; Actualización de listas y Listas principales › precios con apoyo; Maestro de apoyos ›
  $ Apoyo y precios apoyados; Liquidación de apoyos › valor del % Margen Garantizado.
- **Cálculo:**
  ```formula
  mínimo del proveedor = el del apoyo; si está vacío, el Mínimo apoyado por proveedor
  apoyo = costo × (margen garantizado − mínimo del proveedor) / (1 − mínimo del proveedor)
  ```
- **Excepciones:**
  - Un apoyo con su propio mínimo (que puede ser 0 % o negativo) usa el suyo.
  - Un cambio llega a todos los apoyos sin mínimo propio desde la siguiente cotización, pedido,
    lista o recálculo de la liquidación. Las cotizaciones guardadas no cambian hasta refrescarse,
    y los meses de liquidación cerrados tampoco.
  - Para bajar el mínimo a un solo cliente está la solicitud de margen proveedor (ver
    [Excepciones de margen y apoyos internos](excepciones-margen.md#apoyo-interno-margen-proveedor)).
  - Detalle del tipo de apoyo en
    [Mínimo apoyado por proveedor](apoyos-proveedores.md#apoyo-minimo-del-proveedor).
- **Parámetro:** {{parametro:minimo_apoyado_proveedor}} (Ajuste de criterios). Por defecto 13 %;
  acepta de 0 % a 50 %.
- **Ejemplo:** costo 1.000, mínimo 13 % y margen garantizado 18 %: precio apoyado 1.149,43 y
  apoyo 57,47 por unidad.
- **Desde:** 2026-12-10. Decisión de BI: el mínimo del proveedor es opcional y, vacío, se usa este
  valor general.

## Umbral de variación de listas {#ajuste-umbral-variacion-listas}

- **Qué hace:** es la variación mínima frente al precio actual para que una referencia de Listas
  principales salga en «sube» o en «baja». Lo que se movería menos queda «estable».
- **Dónde aplica:** Listas principales › tablero (tendencia de cada referencia).
- **Cálculo:**
  ```formula
  sube solo si: precio mínimo − precio actual ≥ precio actual × umbral
  baja solo si: precio actual − precio óptimo ≥ precio actual × umbral
  ```
- **Excepciones:**
  - «Baja» tiene además sus propias condiciones (sin transición y más de medio punto sobre el
    objetivo): ver [Tendencia «baja»](listas-principales.md#listas-tendencia-baja).
  - Se lee en vivo: un cambio se ve en el tablero sin reconstruir las listas.
  - Ver también [Umbral de variación](listas-principales.md#listas-umbral-variacion).
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios). Por defecto 1 %;
  acepta de 0 % a 10 %.
- **Ejemplo:** con umbral de 1 %, un precio actual de 10.000 sube si el precio mínimo llega a
  10.100; con un mínimo de 10.030 queda estable.
- **Desde:** 2026-12-11. Decisión de BI: el umbral del 1 % existía desde el 2026-11-23 pero no se
  aplicaba; desde el 2026-12-11 se aplica y se cambia aquí.

## Sucursal del proveedor por C.O. {#ajuste-sucursales-proveedor}

- **Qué hace:** dice qué sucursal del proveedor cotiza para cada C.O. cuando el proveedor tiene en
  SIESA una lista de precios por sucursal. SIESA no dice a qué C.O. va cada lista.
- **Dónde aplica:** Cotizador, Actualización de listas, Listas principales y Maestro de apoyos ›
  cotización del proveedor dentro del costo; Ajuste de criterios › reglas de sucursal.
- **Cálculo:**
  ```formula
  cotización del proveedor = la de la sucursal del C.O.; si no la tiene, la de la sucursal general; si tampoco, la mayor de las demás
  ```
- **Excepciones:**
  - Una regla tiene el NIT del proveedor (sin dígito de verificación), su sucursal general (001 si
    no se dice) y al menos un C.O. con su sucursal. Un C.O. que apunte a la sucursal general sobra
    y no se acepta. Un proveedor tiene una sola regla.
  - Un proveedor sin regla, o con la regla apagada, toma la mayor cotización vigente. Eliminar la
    regla hace lo mismo.
  - Nacional, la lista 1 y Market no tienen C.O.: no aplica ninguna regla.
  - La Liquidación de apoyos no usa estas reglas: toma la cotización del C.O. de la venta (ver
    [Costo con el que se liquida](liquidacion-apoyos.md#liquidacion-costo-base)).
  - Cómo se elige el C.O. de cada lista está en
    [Sucursal del proveedor por C.O.](costos-y-margenes.md#sucursal-proveedor-por-co).
- **Parámetro:** {{sucursales_proveedor}} (Ajuste de criterios; solo las reglas encendidas).
- **Desde:** 2026-11-25. Decisión de BI: la sucursal por C.O. se configura aquí; antes Lactalis
  estaba fijo en el sistema para Centro.

## Proveedores que liquidan el apoyo completo {#ajuste-proveedores-liquidacion-completa}

- **Qué hace:** marca los proveedores cuyos apoyos el Validador de pedidos reconoce completos,
  sea cual sea el precio al que se vendió. Los demás proveedores solo reconocen lo que le llegó
  al cliente: el precio del pedido frente al precio negociado del apoyo.
- **Dónde aplica:** Validador de pedidos › margen recompuesto de la línea y del pedido; Ajuste de
  criterios › proveedores que liquidan completo.
- **Excepciones:**
  - Se agrega un proveedor por su código del maestro de proveedores comerciales; un código que no
    está en el maestro no se acepta, ni uno ya agregado.
  - Quitarlo lo devuelve a la regla general: solo cuenta lo que le llegó al cliente por precio.
  - Las Actividades descuento temporal no cambian con esta lista: cuentan solo con el descuento
    de la línea para todos los proveedores.
  - No cambia la Liquidación de apoyos, que cobra el apoyo de cada venta según su tipo.
  - La regla completa está en
    [Recomposición del margen según cómo liquida el proveedor](validador-pedidos.md#validador-recomposicion-liquidacion).
- **Parámetro:** {{proveedores_liquidacion_completa}} (Ajuste de criterios).
- **Desde:** 2026-12-14. Decisión de BI: la lista arrancó con Familia (233) y Unilever (399, 1111
  y 1126). Desde 2026-12-15 solo Familia (233) y Kimberly (COLPAPEL TISSUE, 1098) liquidan
  completo; Unilever pasó a la regla general.

## Cuándo rige un cambio {#ajuste-cuando-rige}

- **Qué hace:** un valor guardado se aplica desde el siguiente cálculo: la siguiente cotización
  que se arme o se refresque, el siguiente pedido validado, la siguiente lista o el siguiente
  recálculo.
- **Dónde aplica:** Ajuste de criterios › parámetros; todas las pantallas que leen estos valores.
- **Excepciones:**
  - Los valores se releen como mucho cada 30 segundos.
  - Lo ya guardado no se recalcula solo: las cotizaciones conservan sus precios y su umbral hasta
    refrescarse, un archivo del validador hasta revalidarse y un mes de liquidación cerrado no
    cambia.
  - Mientras BI no fija un valor, rige el valor por defecto del sistema, y la pantalla lo marca
    así.
  - Cada valor se guarda con hasta seis decimales y dentro de su rango. Guardar el mismo valor de
    hoy no se acepta: no hay nada que cambiar.
- **Desde:** 2026-11-25.

## Historial de cambios {#ajuste-historial}

- **Qué hace:** cada cambio queda registrado con qué se cambió (parámetro, regla de sucursal o
  proveedor que liquida completo), el valor de antes y el de después, la nota, quién y cuándo.
- **Dónde aplica:** Ajuste de criterios › historial.
- **Excepciones:**
  - Eliminar una regla de sucursal o quitar un proveedor también queda en el historial.
  - La nota es opcional y admite hasta 500 caracteres.
  - La pantalla muestra los últimos 50 cambios; el historial completo llega hasta 200.
  - Los criterios de Abastecimiento, que tienen su propio Ajuste de criterios, no salen aquí.
- **Desde:** 2026-11-25. Los proveedores que liquidan completo están en el historial desde el
  2026-12-14.

## Quién ve y quién cambia {#ajuste-quien-cambia}

- **Qué hace:** quien tiene permiso de lectura en Ajuste de criterios ve los valores, las reglas y
  el historial; quien lo gestiona los cambia.
- **Dónde aplica:** Ajuste de criterios.
- **Excepciones:**
  - El módulo viene encendido en BI. Un administrador lo puede encender en otra área.
  - Los administradores de la plataforma siempre lo ven y lo cambian.
  - El Cotizador, el Validador y las demás pantallas leen los valores sin pedir este permiso.
- **Desde:** 2026-11-25. Se llama Ajuste de criterios desde el 2026-12-09 (antes Ajuste de
  costos); los permisos dados no cambiaron.
