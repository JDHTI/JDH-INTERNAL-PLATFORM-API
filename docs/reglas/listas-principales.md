---
titulo: Listas principales
resumen: Cómo el tablero de las 14 listas principales decide qué sube, qué baja y qué espera, cómo se valida y se carga cada precio en SIESA, y cómo se cambia el impuesto licor.
modulos: [listas-principales, validacion-listas, impuesto-licor]
orden: 50
---

Listas principales reúne en un solo tablero las 14 listas que maneja BI: las generales (1, 001,
002, 003, 004, 005 y 009), las mayoristas (1M, 10T, 10U, 11N, 10N y 1DR) y la de Market (35P).
Cada fila es una referencia en una lista. El costo, el margen objetivo y el margen mínimo de cada
fila salen de las reglas de [Costos y márgenes](costos-y-margenes.md). Las listas principales no
aplican apoyos de proveedores.

## Sin apoyos de proveedores {#listas-sin-apoyos}

- **Qué hace:** las listas principales se precian sin apoyos. Ningún apoyo, sea de un cliente, de un grupo empresarial o general, cambia el precio mínimo, el precio óptimo ni el margen de una fila. El margen «con apoyo» de una fila es igual al margen sin apoyo.
- **Dónde aplica:** Listas principales › tablero (precios sugeridos, márgenes, tendencias y chips).
- **Excepciones:**
  - El cliente con un apoyo recibe su precio por cotización, y el Validador de pedidos recompone su margen con el apoyo.
  - Actualización de listas (las demás listas) sigue mostrando y aplicando los apoyos de sus clientes.
  - Las filas se recalculan en la siguiente sincronización; los precios ya cargados en SIESA no cambian solos.
- **Ejemplo:** la 21674 en la lista 001 tomaba el apoyo de 15 % de DARTUL S.A.S., un solo restaurante: el óptimo bajó a $27.136 y el margen para los demás clientes quedó en 6,5 %. Sin apoyo, el óptimo es el costo al margen objetivo: 25.372,08 / 0,82 = $30.942.
- **Desde:** 2026-12-15. Decisión de BI. Antes se aplicaba el apoyo más barato entre los que cubrían al menos a un cliente de la lista.

## Una actualización vigente por lista {#listas-tablero-actualizacion-vigente}

- **Qué hace:** cada lista principal tiene una sola actualización vigente, la última que se armó. El tablero lee las filas de las 14 actualizaciones vigentes como una sola tabla y cada cambio (precio, estado, observación) va a la actualización de la lista de esa fila.
- **Dónde aplica:** Listas principales › tablero.
- **Excepciones:**
  - Una lista que todavía no se ha armado aparece en el tablero sin filas.
  - Cualquiera con permiso de edición en el módulo edita todas las listas, aunque las haya armado otra persona; quien tiene permiso de lectura las ve todas.
  - Las listas principales solo se trabajan aquí: Actualización de listas no las abre.
- **Desde:** 2026-11-12. Fecha en que se validaron las 14 listas contra el DWH.

## Sincronización con la carga del día {#listas-sincronizacion-diaria}

- **Qué hace:** arma o refresca las 14 listas una tras otra con las listas de precios, el inventario y las ventas del día de SIESA. La primera vez crea la actualización de cada lista; después la refresca y conserva, por referencia, los precios nuevos, los estados de revisión y las observaciones.
- **Dónde aplica:** Listas principales › tablero, botones «Armar lista general» y «Sincronizar con la carga del día».
- **Excepciones:**
  - Corre sola de lunes a viernes, cuando el DWH termina la carga de abastecimiento (lista hacia las 9:00 a. m.).
  - También se lanza a mano. No se puede lanzar si ya hay una sincronización en cola o en curso, ni si las tareas en segundo plano están apagadas.
  - Una lista que falla no detiene las demás: el resultado de la corrida dice cuáles fallaron y por qué.
  - La corrida la hace el usuario de sistema «Sincronización de listas».
- **Desde:** Sin fecha registrada.

## Precio piso {#listas-precio-piso}

- **Qué hace:** el piso de cada fila es su precio mínimo: el precio más bajo cuyo margen llega al margen mínimo de la fila. Se calcula con el costo más alto de la fila, sin apoyos (ver [Sin apoyos de proveedores](#listas-sin-apoyos)).
- **Dónde aplica:** Listas principales › tablero (tendencias y chips de margen).
- **Cálculo:**
  ```formula
  precio mínimo = costo / (1 − margen mínimo), redondeado hacia arriba al peso
  costo = el mayor entre cotización, inventario y alza pendiente, por el factor de la familia de la lista
  ```
- **Excepciones:**
  - Una fila sin costo o sin margen mínimo no tiene precio mínimo y no entra en ninguna tendencia.
  - El detalle del costo y del margen mínimo está en [Costos y márgenes](costos-y-margenes.md).
- **Ejemplo:** costo 8.000 y margen mínimo 19 %: precio mínimo = 8.000 / 0,81 = 9.877.
- **Desde:** 2026-12-02. Del 2026-12-02 al 2026-12-15 el piso descontaba el apoyo del proveedor; desde el 2026-12-15 las listas principales no aplican apoyos.

## Umbral de variación {#listas-umbral-variacion}

- **Qué hace:** fija el cambio mínimo del precio actual para que una fila cuente como «sube» o «baja». Un cambio menor, en cualquiera de los dos sentidos, deja la fila «estable»: nadie actualiza una referencia por una diferencia de 0,3 %.
- **Dónde aplica:** Listas principales › tablero (tendencias y chip «alza»).
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios).
- **Desde:** 2026-12-11. Decisión de BI: el umbral del 1 % existía desde el 2026-11-23 pero ninguna consulta lo usaba; ese día 21 filas salían en «sube» y 236 en «baja» por menos de 1 %, y desde entonces BI lo ajusta en Ajuste de criterios.

## Tendencia «sube» {#listas-tendencia-sube}

- **Qué hace:** marca las filas cuyo precio actual en la lista está por debajo del precio piso, por lo menos en el umbral de variación. Es exactamente «margen actual con apoyo bajo el mínimo».
- **Dónde aplica:** Listas principales › tablero, filtro de tendencia.
- **Cálculo:**
  ```formula
  sube: precio actual < precio mínimo, y precio mínimo − precio actual ≥ precio actual × umbral
  ```
- **Excepciones:**
  - Una fila bajo el piso por menos del umbral es «estable».
  - Una fila sin precio actual (o con el precio marcador de $1) no entra: es «sin precio».
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios).
- **Ejemplo:** con umbral de 1 %, precio actual 10.000 y precio mínimo 10.250: la diferencia (250) es mayor que 100, así que sube. Con precio mínimo 10.050 la diferencia es 50 y la fila es «estable».
- **Desde:** 2026-11-26. Decisión de BI: lo que está bajo el piso sube. El umbral se aplica desde el 2026-12-11.

## Tendencia «baja» {#listas-tendencia-baja}

- **Qué hace:** marca las filas que pueden bajar de precio: están en el piso o por encima, no están en transición, su margen con apoyo pasa de medio punto sobre el objetivo y el precio óptimo está por lo menos el umbral por debajo del actual.
- **Dónde aplica:** Listas principales › tablero, filtro de tendencia.
- **Cálculo:**
  ```formula
  baja: precio actual ≥ precio mínimo, sin transición,
        margen con apoyo > margen objetivo + 0,5 puntos,
        y precio actual − precio óptimo ≥ precio actual × umbral
  ```
- **Excepciones:**
  - Una fila que pasa de medio punto sobre el objetivo y no tiene precio óptimo también es «baja».
  - Si el precio óptimo está a menos del umbral por debajo del actual, la fila es «estable».
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios). El medio punto de tolerancia es fijo.
- **Ejemplo:** objetivo 20 %, margen con apoyo 23 %, precio actual 10.000 y óptimo 9.500, con umbral de 1 %: 500 ≥ 100, la fila baja. Con óptimo 9.950 es «estable».
- **Desde:** 2026-12-09. Decisión de BI: «baja» es solo lo que pasa de medio punto sobre el objetivo (el chip «encima»). Antes toda fila en el piso o por encima contaba como «baja», aunque estuviera en el objetivo.

## Tendencia «estable» {#listas-tendencia-estable}

- **Qué hace:** marca las filas que no conviene mover: las que están bajo el piso por menos del umbral, y las que están en el piso o por encima, no están en transición y tienen el margen con apoyo hasta medio punto sobre el objetivo o un precio óptimo a menos del umbral por debajo del actual.
- **Dónde aplica:** Listas principales › tablero, filtro de tendencia.
- **Cálculo:**
  ```formula
  estable: (precio actual < precio mínimo y precio mínimo − precio actual < precio actual × umbral)
        o (precio actual ≥ precio mínimo, sin transición, y
           (margen con apoyo ≤ margen objetivo + 0,5 puntos
            o precio actual − precio óptimo < precio actual × umbral))
  ```
- **Excepciones:** una fila en el piso o por encima a la que le falta el margen con apoyo o el margen objetivo también es «estable».
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios).
- **Desde:** 2026-12-09. Junto con «sube», «baja» y «transición» reparte todas las filas que tienen precio actual y precio mínimo.

## Tendencia «transición» {#listas-tendencia-transicion}

- **Qué hace:** marca las filas cuyo precio bajaría pero todavía se vende un lote viejo más caro: el costo promedio del inventario está más de 2 % por encima de la cotización del proveedor. Mientras eso pase, el precio sugerido (óptimo) se queda en el precio actual. El precio baja una sola vez, cuando el lote viejo se venda, y no a pasos.
- **Dónde aplica:** Listas principales › tablero, filtro de tendencia y precio óptimo de la fila.
- **Cálculo:**
  ```formula
  lote viejo más caro: costo de inventario > cotización × (1 + 2 %)
  transición: precio actual ≥ precio mínimo, lote viejo más caro y precio óptimo < precio actual
  precio óptimo en transición = precio actual
  ```
- **Excepciones:**
  - Una subida nunca se retiene: la transición solo detiene bajadas.
  - Sin costo de inventario o sin cotización (o con alguno de un peso o menos) no hay lote que esperar.
  - Se comparan los costos sin el factor de la lista.
  - El 2 % es un ajuste del servidor, no de Ajuste de criterios: cambiarlo lo hace TI.
- **Ejemplo:** la referencia 1642 se compraba a 5.088 hasta agosto y a 2.700 desde entonces. Con inventario en 3.067 y cotización en 2.700 (2.700 × 1,02 = 2.754), la fila está en transición y su óptimo es el precio actual. Sin esta regla el precio se habría bajado seis veces en dos meses.
- **Desde:** 2026-12-04. Desde el 2026-12-09 solo cuenta el inventario por encima de la cotización; antes también se comparaba con la última alza de precio.

## Sin precio {#listas-sin-precio}

- **Qué hace:** separa las filas que están en la lista sin precio actual, o con un precio marcador de $1 o menos. No entran en ninguna tendencia porque no hay precio actual que comparar.
- **Dónde aplica:** Listas principales › tablero, botón «Sin precio de lista».
- **Excepciones:**
  - Las referencias «por asignar» no cuentan aquí: no están en la lista.
  - Con «Con existencia» encendido, el filtro muestra solo las que tienen existencia y no tienen precio.
- **Desde:** Sin fecha registrada.

## Chips de margen {#listas-chips-margen}

- **Qué hace:** reparten las filas que se pueden juzgar (con precio actual, margen con apoyo y margen objetivo) según dónde deja el margen el precio actual de la lista.
  - **Alza:** la misma regla que «sube».
  - **Objetivo:** no está en alza y su margen con apoyo llega hasta medio punto sobre el objetivo. Incluye las que están bajo el objetivo pero sobre el piso, y las que están bajo el piso por menos del umbral.
  - **Encima:** no está en alza y su margen con apoyo pasa de medio punto sobre el objetivo.
- **Dónde aplica:** Listas principales › tablero, chips de margen.
- **Cálculo:**
  ```formula
  alza: igual que sube
  objetivo: no alza y margen con apoyo ≤ margen objetivo + 0,5 puntos
  encima: no alza y margen con apoyo > margen objetivo + 0,5 puntos
  ```
- **Excepciones:** cada chip muestra cuántas filas traería con los demás filtros puestos.
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios), a través de «alza». El medio punto de tolerancia es fijo.
- **Desde:** 2026-11-12, fecha del medio punto de tolerancia. «Alza» sigue la regla de «sube» desde el 2026-11-26.

## Chip de alerta {#listas-chip-alerta}

- **Qué hace:** marca las referencias activas que necesitan revisión: su margen con apoyo está bajo el margen mínimo, no tienen costo o la lista tiene un precio marcador de $1 o menos.
- **Dónde aplica:** Listas principales › tablero, chip «alerta».
- **Cálculo:**
  ```formula
  alerta: referencia activa y (margen con apoyo < margen mínimo, o sin costo, o precio marcador)
  ```
- **Excepciones:** una referencia inactiva en SIESA nunca está en alerta.
- **Desde:** Sin fecha registrada.

## Margen de cada lista {#listas-margen-por-familia}

- **Qué hace:** cada lista principal toma el margen objetivo de su familia, sea cual sea el canal de sus clientes.
  - Generales (1, 001, 002, 003, 004, 005 y 009): Margen Lista 1 (Food Service).
  - Mayoristas (1M, 10T, 10U, 11N, 10N y 1DR): Margen Mayorista.
  - Market (35P): Margen Market Apartadó.
- **Dónde aplica:** Listas principales › tablero (margen objetivo, margen mínimo, precio mínimo y precio óptimo).
- **Excepciones:** ninguna. Desde el 2026-12-15 un apoyo con margen requerido ya no reemplaza al de la familia, porque las listas principales no aplican apoyos.
- **Desde:** 2026-11-26. Antes salía del canal con más clientes en la lista: la 1DR tomaba Food Service y 1.564 de sus 1.644 filas aparecían bajo el mínimo.

## Bodegas y existencia de cada lista {#listas-bodegas-de-cada-lista}

- **Qué hace:** cada lista lee la existencia de sus propias bodegas. Por defecto el tablero muestra solo lo que tiene existencia.

  | Listas | Bodegas |
  | --- | --- |
  | 001, 1M | MDE1, MDE3 |
  | 002, 10T | OCC1, OCC16 |
  | 003, 10U | BTA8, BTA9 |
  | 004, 11N | CTG1, CTG15 |
  | 005, 10N | BGA1 |
  | 009, 1DR | BAQ1, BAQ2 |
  | 35P | URA6 |
  | 1 | las 11 bodegas anteriores, salvo URA6 |

- **Dónde aplica:** Listas principales › tablero, botón «Con existencia» y filtro de bodegas.
- **Excepciones:**
  - Una fila que la sincronización leyó en 0 no aparece con «Con existencia» encendido. Una cuya existencia no se pudo leer (por ejemplo, con el DWH caído) sí aparece.
  - Con el filtro de bodegas quedan solo las listas que tienen alguna de esas bodegas, y la existencia que se muestra es la suma de las bodegas elegidas.
  - El costo no cambia con este mapa: sigue saliendo de las bodegas del costo de la lista.
- **Desde:** 2026-11-26. Decisión de BI: el mapa de bodegas por lista. «Con existencia» filtra desde el 2026-11-23 y es un botón desde el 2026-11-25.

## Pendientes por asignar {#listas-por-asignar}

- **Qué hace:** una referencia activa, con existencia en alguna de las bodegas de una lista y sin precio en esa lista, entra al tablero como fila agregada «por asignar». Se trabaja como cualquier fila: trae costo, precio sugerido y existencia, se le pone precio, se valida y sale en el plano de su lista, que crea el precio en SIESA.
- **Dónde aplica:** Listas principales › tablero, filtro «Por asignar».
- **Excepciones:**
  - Cada sincronización las recalcula. Una que nadie tocó sale cuando se queda sin existencia o cuando SIESA ya tiene su precio.
  - Una que ya tiene precio nuevo, estado de revisión, observación o carga se queda aunque se agote.
  - Cuando SIESA ya tiene su precio, vuelve como fila normal de la lista y no queda repetida.
  - Si el DWH no responde, las agregadas se quedan como estaban.
  - Las referencias quitadas de la lista con la plantilla no vuelven.
- **Ejemplo:** la 28297 tiene existencia en MDE1 y precio en la lista 1, pero no en la 001: aparece por asignar en la 001.
- **Desde:** 2026-12-02. Decisión de BI.

## Estados de revisión {#listas-estados-revision}

- **Qué hace:** cada fila tiene un estado de revisión, que también es un chip del tablero.
  - **Sin marcar:** nadie ha revisado su precio.
  - **Por validar:** quien la edita dice que su precio está listo.
  - **Validada:** quien valida aceptó el precio; espera en «Por cargar» hasta que se cargue en SIESA.
  - **Cargada:** su precio ya se cargó en SIESA. Conserva «validada» y queda unida a la carga.
- **Dónde aplica:** Listas principales › tablero (chips de revisión) y por cargar.
- **Excepciones:** para marcar una fila «por validar» o «validada» la referencia debe estar activa en SIESA, tener precio nuevo y tener unidad. Una fila cargada conserva su estado hasta que le cambien el precio, salvo que SIESA no tenga el precio cargado (ver [Carga no aplicada en SIESA](#listas-carga-no-aplicada)).
- **Desde:** 2026-11-19. Desde ese día solo las listas principales se revisan referencia por referencia; Actualización de listas se valida completa.

## Carga no aplicada en SIESA {#listas-carga-no-aplicada}

- **Qué hace:** una fila «cargada» cuyo precio vigente en SIESA no es el que se cargó queda señalada con el chip «No aplicada en SIESA». Si se le vuelve a poner el precio, aunque sea el mismo, o se le aplica el precio óptimo o el mínimo, sale de la carga y vuelve a «Por cargar» como validada.
- **Cálculo:** `no aplicada = cargada ∧ precio actual ≠ precio cargado ∧ la lista se sincronizó después de marcar la carga ∧ el día de esa sincronización (Bogotá) ≥ fecha de activación`. El precio actual es el que SIESA tenía en la última sincronización de la lista.
- **Dónde aplica:** Listas principales › tablero (chip de revisión y conteo por lista) y precio por fila o acciones sobre la selección.
- **Excepciones:**
  - Antes de la fecha de activación, o si la lista no se ha sincronizado desde que se marcó la carga, la fila no se señala: SIESA puede no tener aún el precio.
  - Si SIESA ya tiene el precio cargado, poner el mismo precio no cambia nada y la fila sigue «cargada».
  - También se señala si alguien cambió el precio directamente en SIESA después de la carga.
- **Ejemplo:** la 10734 de la lista 001 se marcó cargada a $64.874 el 15 de diciembre con activación el 16, y SIESA siguió con $55.143. Antes de este cambio, poner de nuevo $64.874 no la movía de «Cargada».
- **Desde:** 2026-12-17. Decisión de BI.

## Un precio nuevo empieza otra revisión {#listas-precio-nuevo-validada}

- **Qué hace:** cuando a una fila le cambian el precio nuevo, o le ponen el mismo a una carga no aplicada en SIESA, sale de cualquier carga y empieza un ciclo nuevo. En el tablero queda «validada» de inmediato, a nombre de quien puso el precio, porque quien pone el precio ya lo revisó, y pasa directo a «Por cargar». Vale también para «Precio óptimo» y «Precio mínimo» aplicados a una selección.
- **Dónde aplica:** Listas principales › tablero (precio por fila y acciones sobre la selección).
- **Excepciones:**
  - Si la referencia está inactiva o no tiene unidad, la fila queda «sin marcar».
  - Borrar el precio nuevo («Limpiar») deja la fila «sin marcar».
  - Lo hace cualquiera con permiso de edición en el módulo, valide o no. Marcar «validada» a mano en el chip de la fila sigue siendo solo de quien valida.
- **Desde:** 2026-12-02. Decisión de BI: quien pone el precio ya lo revisó.

## Quién valida {#listas-quien-valida}

- **Qué hace:** solo quien valida las listas (los analistas y el líder de BI con el permiso de validación de listas) y los administradores marcan una fila «validada» o la sacan de «validada», descargan los archivos de «Por cargar» y marcan la carga.
- **Dónde aplica:** Listas principales › tablero (chip de revisión) y por cargar.
- **Excepciones:**
  - Una referencia no puede estar validada y sin cargar en dos actualizaciones de la misma lista: la segunda validación se rechaza.
  - Quien edita sin validar puede pasar filas a «por validar» o «sin marcar», pero no tocar una fila validada.
- **Desde:** Sin fecha registrada.

## Carga en SIESA {#listas-carga-siesa}

- **Qué hace:** las filas validadas y sin cargar de cada lista esperan en «Por cargar». Quien valida descarga sus archivos, los carga en SIESA y marca la carga.
  - **Archivos:** el libro de Excel (hojas «Precios» e «Impuestos en valor») o el plano (registros 0126 de precio y 0127 de impuesto en valor). Llevan el precio nuevo de cada referencia en su unidad y, si tiene impuesto licor, su valor.
  - **Un solo archivo para todas las listas:** por defecto se descarga un archivo con todas las listas que tienen filas por cargar, ordenado por lista y referencia. Cada fila lleva su lista, así que una referencia pendiente en dos listas sale dos veces. Si hace falta actualizar una sola lista, se descarga el archivo de esa lista.
  - **Fecha de activación:** mañana si no se da; nunca anterior a hoy.
  - **Marcar como cargado:** las filas quedan «cargada» con la fecha de activación y quien cargó. Con el archivo de todas las listas se guarda una carga por lista, todas a la vez: si una fila ya no está por cargar, no se marca ninguna.
- **Dónde aplica:** Listas principales › por cargar.
- **Excepciones:**
  - Si una referencia quedó validada dos veces en la lista, sale la validación más reciente.
  - Si una fila salió de «Por cargar» después de descargar los archivos (le cambiaron el precio o ya se cargó), la carga se rechaza completa y hay que volver a descargar.
- **Desde:** Sin fecha registrada. El archivo único de todas las listas rige desde el 2026-12-15.

## Última venta {#listas-ultima-venta}

- **Qué hace:** cada fila muestra la última venta de la referencia en los últimos 12 meses, leída de las ventas a las sucursales activas asignadas a la lista. Si la lista tiene más de 1.000 sucursales activas, se lee la última venta de toda la compañía.
- **Dónde aplica:** Listas principales › tablero (última venta de la fila) y detalle de la fila (venta por mes).
- **Excepciones:**
  - Si la lista no tiene sucursales activas, se usan todas sus sucursales.
  - La lista 1 (más de 28 mil sucursales) lee la última venta de toda la compañía.
- **Ejemplo:** la 002 tiene unas 70 sucursales activas, así que solo 199 de sus 4.141 filas tenían venta el 2026-12-11. La referencia 4611 se vende mucho en el C.O. 002 (Cali), pero a clientes de las listas 1 y 88P, y en la 002 sale sin venta.
- **Pendiente:** BI evalúa leer la última venta de las listas generales regionales (001 a 009) por su C.O. en lugar de por las sucursales asignadas, porque los colaboradores leen «lista 002» como «C.O. 002». No está decidido; el código sigue leyendo las sucursales asignadas.
- **Desde:** Sin fecha registrada.

## Valor del impuesto licor por regional {#licor-valor-por-regional}

- **Qué hace:** un licor lleva su impuesto como un valor por unidad en cada precio de cada lista. Las listas de la Costa (004, 11N, 22N, 36J y 46V) pagan el valor Costa y todas las demás el Nacional. La regional no sale del C.O.: la 009 es de la Costa y paga el Nacional.
  - **Valor Nacional:** el de la lista 1; si no lo tiene, el más común entre las listas nacionales.
  - **Valor Costa:** el más común entre las listas de la Costa; si ninguna tiene precio, el Nacional.
- **Dónde aplica:** Listas principales › impuesto licor.
- **Excepciones:** solo cuentan las listas activas y los productos activos con llave de impuesto licor.
- **Desde:** 2026-11-12. Listas de la Costa tal como SIESA las tenía ese día.

## Revisión del impuesto licor {#licor-revision}

- **Qué hace:** la pantalla muestra cada licor activo con sus valores Nacional y Costa, cada valor distinto con sus listas, los valores del maestro de márgenes y lo que no cuadra.
  - **Varios valores:** valores distintos entre listas de la misma regional.
  - **Sin valor:** una lista con precio real (más de $1) y sin impuesto.
  - **Difiere del maestro:** el valor de las listas no es el del maestro de márgenes.
  - **Licores sin llave:** productos activos de un grupo impositivo de licores (0503, 0507 o 0509) sin la llave de impuesto licor. El área decide si deben llevarla.
- **Dónde aplica:** Listas principales › impuesto licor.
- **Excepciones:** la ven quienes leen Listas principales o administran el impuesto licor.
- **Desde:** Sin fecha registrada.

## Listas fuera del impuesto licor {#licor-listas-excluidas}

- **Qué hace:** las listas 25, EMP y PRM no cuentan en el impuesto licor: no entran en los valores Nacional y Costa, en lo que no cuadra, en las listas de cada licor, en el conteo de licores sin llave ni en las filas y archivos de un cambio masivo.
- **Dónde aplica:** Listas principales › impuesto licor.
- **Excepciones:** los códigos se comparan sin importar mayúsculas o minúsculas.
- **Desde:** 2026-11-25.

## Cambio masivo del impuesto licor {#licor-cambio-masivo}

- **Qué hace:** cambia los valores Nacional y Costa de uno o más licores y deja sus archivos listos de inmediato, sin validación.
  - Al crear el cambio se leen los precios vigentes de todas las listas activas donde el licor tiene precio y se fijan en el cambio.
  - Los archivos llevan dos páginas: el precio de cada lista, igual al que tiene, y el valor nuevo del impuesto (Costa para las listas de la Costa, Nacional para el resto).
  - Al marcarlo cargado, el maestro de márgenes toma los valores nuevos (Nacional, Costa y grupo).
  - Un cambio que no se cargó se puede anular, con un motivo opcional; sus archivos ya no se descargan.
- **Dónde aplica:** Listas principales › impuesto licor.
- **Excepciones:**
  - Solo lo hacen los colaboradores con permiso de administrar el impuesto licor y los administradores.
  - Hasta 200 productos por cambio, sin repetir. Cada producto debe estar activo y tener llave de impuesto licor.
  - Cada valor es un número de 0 en adelante. Un valor de 0 escribe el precio sin registro de impuesto.
  - La fecha de activación es mañana si no se da y no puede ser anterior a hoy. Si los archivos se descargan después de esa fecha, salen con la fecha de hoy para que SIESA los acepte.
  - Si ninguna lista activa tiene precio para los productos elegidos, el cambio no se crea.
- **Desde:** Sin fecha registrada. Los archivos descargados después de la fecha de activación salen con la fecha de hoy desde el 2026-11-20.
