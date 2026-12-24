# Cotizador

Cada asesor comercial revisa, por cliente, la lista de precios que ese cliente viene pagando
y la ajusta. Parte del **último precio de venta** de cada referencia que se le vendió en una
ventana de 6 o 12 meses, lo cruza con el **costo** (el mayor entre la cotización del proveedor
y el inventario), el **margen objetivo** del [maestro de márgenes](margenes-productos.md) y los
**apoyos vigentes** del [maestro de apoyos](apoyos-proveedores.md) (igual que el
[validador de pedidos](validador-pedidos.md)). El asesor confirma la lista, BI la valida y
entonces se generan el Excel `ACTUALIZACION LISTAS PRECIOS` y el plano de importación de SIESA
(registros `0112`/`0126`/`0127`) para actualizar la lista del cliente o crear una nueva; cuando BI
los carga en SIESA, la marca como cargada. También se cotiza a un **cliente temporal** (que aún no
está en SIESA).

Módulo `quotations`. Migraciones `0037_quotations`, `0038_quotation_review`,
`0050_quotation_local_lines` (categoría de la línea y productos solo para cotización),
`0051_quotation_offer` (oferta al cliente y cantidades) y
`0052_quotation_upload_flow` (estados de carga, CO elegido, cliente temporal, variación en la
oferta). Área: Comercial (`/comercial/cotizador`). Datos del DWH: [cotizador-dwh.md](cotizador-dwh.md).

`0051` también creó la tabla `quotation_requested_products` y la columna
`quotation_lines.requested_product_id` para un registro de productos solicitados que se retiró
antes de salir a producción. Quedan en la base sin uso: nada las lee ni las escribe, y las líneas
nuevas guardan `NULL` en la columna.

El mismo motor actualiza una lista vigente de SIESA en el módulo de BI
[Actualización de listas](actualizacion-listas.md) (`kind = 'lista'`): sin oferta y comparando
contra el precio de la lista.

**Reglas para BI, manual para Comercial**: las reglas de cálculo (este documento y
`GET /quotations/rules`) son de BI: las ven quienes validan el cotizador, las listas principales
y los administradores (`can_see_rules` en `/permissions`); para el resto `/rules` responde 403.
Comercial lee el **manual operativo** (`GET /quotations/manual`, `domain/manual.py`): crear,
qué significa cada columna, apoyos y validación, sin fórmulas, costos ni bodegas. El buscador de
clientes encuentra también por grupo empresarial y lo devuelve (`business_group`).

Las reglas de costo, bodega, redondeo e impuesto son las del área de listas de precios, escritas
en la skill del proyecto [`lista-precios`](../.claude/skills/lista-precios/SKILL.md). El cotizador
las centraliza en `app/modules/quotations/domain/pricing.py`; si la skill cambia, se cambia ahí.

## Cómo se arma una cotización

1. **Cliente**: un NIT, con todas sus sucursales. Del DWH (`consumo.clientes`) se toman el canal
   (`cod_canal`), la lista de precios SIESA (`lista_precio_id`) y el vendedor de las sucursales
   activas del **canal más alto** (2026-12-24, `rules.leading_branches`): Food service, Market,
   Masivo food, Mayoristas, según el margen de cada sucursal (`branch_margins`). Entre ellas
   decide la mayoría; si tienen varias listas, la más alta sobre los productos que comparten
   (`highest_price_list`). Las líneas usan el margen de ese canal. Nunca se rechaza por listas o
   canales distintos (del 2026-12-04 al 2026-12-24 respondía 422 `elige_sucursal`): lo advierte
   (`listas_distintas`, `canales_distintos`, `co_distintos`). Las referencias del histórico quedan atadas a la lista que
   el cliente tiene asignada.
   - **CO que factura** (`billing_center_code`, de `cod_co_factura`): si alguna sucursal activa
     factura desde un CO de la Costa (`004`), se toma el CO de la Costa más frecuente entre ellas
     (paga el impuesto de licores de la Costa); si no, el más frecuente. `co_distintos` sigue
     avisando que facturan desde varios.
   - **CO del costo** (`cost_centers`): de qué bodegas sale el costo de cada línea.
     - **Nacional** (`cost_centers` vacío): el **mayor costo de todas las bodegas**, referencia por
       referencia (las 17 bodegas de la lista 1, tabla del paso 4). Es el valor inicial de un cliente
       **nacional**: el que factura desde varios CO (`co_distintos`), si su lista no tiene bodegas
       propias. Nacional va sola: no se combina con otros CO.
     - **Un CO**: sus bodegas. Es el valor inicial de un cliente que factura desde un solo CO.
     - **Varios CO**: cada referencia toma el **más costoso** de ellos, y la línea dice cuál fue
       (`cost_center`). Un empate va al primero por código.
   - **CO elegido**: el asesor puede cambiar el CO del costo (al crear, un CO con
     `billing_center_code`; después, Nacional o uno o varios CO con `PATCH /billing-center`).
     `billing_center_source` dice `auto` o `manual`; un refresco conserva la elección. Cambiarla
     recalcula cada línea con la regional (impuesto de licores) y las bodegas, y vuelve a borrador.
     Una lista con bodegas fijas (tabla del paso 4, y la lista 1) las conserva aunque cambie el CO
     (`centers_set_cost: false`): el CO decide las bodegas de las listas fuera de la tabla y de un
     cliente temporal.
   - **Bodegas dentro de un CO** (2026-11-20): al elegir uno o varios CO se pueden marcar, en
     cada uno, sus **bodegas principales** (`BP`) o de **solicitudes puntuales** (`BSP`). La
     lista sale del maestro de bodegas de SIESA (`consumo.bodegas.clasificacion_bodega`,
     filtrado por el código, nunca por la descripción) y llega con cada CO en
     `GET /billing-centers`; no está fija en el código.
     - **Solo por grupos** (2026-11-25): la pantalla muestra los grupos (principales,
       solicitudes puntuales, promocionales), no cada bodega (`cost_warehouse_groups` en
       `PATCH /billing-center`). El API abre cada grupo en sus bodegas y guarda las dos cosas:
       el grupo (`warehouse_groups`, lo que vuelve en `cost_warehouse_groups`) y el desglose
       (`cost_warehouses`, `promo_warehouses`), que es lo que costea. Unas bodegas sueltas que
       dejan un grupo a medias dan 422. Una cotización con bodegas marcadas una por una antes
       de ese día conserva su desglose.
     - Un CO con bodegas marcadas toma el costo y las existencias **solo de esas**: el mayor
       costo con existencia entre ellas (la misma regla del paso 3). Las referencias
       `CONGELADOS` y `REFRIGERADOS` leen la cava del CO si se marcó; el resto, las demás
       marcadas. Si no se marcó ninguna de su tipo, leen todas las marcadas.
     - Un CO sin bodegas marcadas sigue como hoy (sus bodegas de la tabla del paso 4).
     - Con bodegas marcadas, el CO decide el costo **aunque la lista tenga bodegas fijas**
       (`centers_set_cost: true`). Así una actualización de la lista 001 puede costear desde
       MDE4.
     - Entre varios CO, cada referencia se sigue quedando con el más costoso (`cost_center`).
     - **Bodegas promocionales** (`PROMO`, 2026-11-20): las que SIESA marca como promocionales
       (`consumo.bodegas.promocional = 'Si'`, grupo 23), cada una en su CO (hoy 18, también
       en Urabá y Valledupar). Se suman a las del CO, marcadas o no, y cada referencia las lee
       (también congelados y refrigerados): si las del CO y las promocionales tienen
       existencia, gana el mayor costo. También suman a las existencias. La cotización las
       guarda aparte (`promo_warehouses`); la API las recibe y devuelve en la misma lista
       `cost_warehouses`.
     - Nacional va sola: no lleva bodegas. Un refresco conserva la elección. Volver a elegir los
       CO sin bodegas la borra.
     - La cabecera lo dice en `stock_source` («Bodegas MDE1, MDE4», o «Mayor costo entre C.O.
       001: Bodegas MDE4; C.O. 003: BTA9 / BTA8 (congelados y refrigerados)»).
   - **Comparar antes de elegir**: con dos o más CO marcados, `GET
     /cost-centers/compare?codes=…` dice cuál cuesta más para las referencias de la cotización: el
     de mayor suma de costos unitarios sobre las referencias con costo en todos. Solo el código, sin
     montos; `null` si empatan o si la lista tiene bodegas propias.
   - **Empezar vacía** (`with_history: false` al crear): un cliente de SIESA sin el histórico de
     ventas. El asesor agrega las referencias; un refresco las revalida y nunca trae el histórico.
2. **Último precio** (`consumo.ventas`): por referencia se toma la **última venta de cada CO que
   facturó** (`ventas.co`) en la ventana y, entre ellas, la de **mayor precio neto**; su fecha,
   documento y unidad son los `last_*`. Dentro de un CO, un empate de fecha va al documento mayor,
   luego al precio mayor y a la llave de línea; entre CO, un empate de precio va a la más reciente.
   `sales_in_window` cuenta todas las ventas de la referencia. Solo ventas (no devoluciones) con
   cantidad y subtotal mayores que cero. El precio es `subtotal / cantidad`: neto de descuentos,
   **antes de IVA** y **por unidad de inventario** (una caja C45 vendida a 149.551 es 3.323,36 por
   unidad).
   - **Lectura**: primero las llaves del cliente (`consumo.clientes`) y luego sus ventas por esas
     llaves (`cliente_key = ANY(...)`, que usa el índice). Con el NIT en una subconsulta, el
     planificador recorría por fecha todas las ventas de la compañía del último año (2,3 millones
     de líneas): con el caché frío pasaba de los 30 s del límite y la cotización respondía «No se
     pudo consultar el datawarehouse» (medido el 2026-11-11 con Sodexo: 33,6 s en frío; por
     llaves, 1,4 s). Las lecturas del cotizador corren sin JIT (`jit = off`, unos 2 s menos cada
     una), y si una se pasa del tiempo el mensaje lo dice: «El datawarehouse tardó más de 30 s en
     responder». El histórico de ventas tiene su propio límite, 90 s
     (`QUOTATIONS_DWH_SALES_TIMEOUT_SECONDS`, 2026-11-19); desde el 2026-11-20 también lo usan
     las últimas ventas de una actualización de lista, que leen además sus sucursales y sus
     precios a la vez (la sincronización de listas principales da 180 s). Una conexión del pool que el servidor
     o la red cerraron mientras estaba inactiva se reintenta una vez (antes salía como 500 la
     primera vez y el reintento cargaba de inmediato).
3. **Costo**: el **mayor** entre:
   - la **cotización vigente del proveedor** (`consumo.cotizaciones_proveedores`: vigente, ítem
     activo, unidad `UNID` o `KL`): `redondear(costo_bruto) × (1 + ICUI/100) + IBUA`, la mayor por
     referencia.
     - **Sucursal del proveedor por C.O.** (2026-11-25, [ajuste-costos.md](ajuste-costos.md)):
       algunos proveedores tienen una lista por sucursal. SIESA no llena el C.O. de la
       cotización, así que BI define en Ajuste de criterios qué sucursal cotiza para cada C.O.
     - Un proveedor con regla toma, por referencia, la cotización de la sucursal del C.O. del
       plan; si no la tiene, la de su sucursal general; si tampoco, las demás.
     - Hoy son dos:
       - Team Foods: el C.O. 001 (Antioquia, y las listas 001, 1M y 10X) con la sucursal 002;
       - Lactalis: el C.O. 003 (Centro, y las listas 003, 10U y 10S) con la 003.
     - Nacional y la lista 1 no aplican reglas: toman la mayor.
     - Antes Lactalis estaba fijo en el código, y en Centro sus referencias sin cotización en la
       003 se quedaban sin costo de cotización;
   - el **costo promedio de inventario** (`consumo.inventario_fecha`, la foto de SIESA de la
     mañana) de la bodega de la lista, redondeado al peso. La **bodega 2** (cuarto frío) aplica
     solo a las referencias de línea `CONGELADOS` y `REFRIGERADOS` (`consumo.productos.linea`);
     el resto usa la bodega 1. Oriente (BGA1) y Market (URA6) no tienen cuarto frío aparte: la
     bodega 2 es la misma bodega 1.
     **Solo cuentan las bodegas con existencia** (`existencia > 0`, desde el 2026-11-19): en
     Nacional o la lista 1, el mayor costo de las bodegas que tienen la referencia; con varios CO,
     un CO sin existencia no compite con su costo de inventario si otro tiene (sí con la
     cotización del proveedor, que no es de una bodega). Si ninguna bodega tiene existencia, se
     conserva su último costo promedio para no dejar la línea sin costo. Aplica igual a la
     comparación de CO, a Actualización de listas, a Listas principales y al costo de los apoyos;
   - el **costo nuevo de un alza pendiente**: si la alza más reciente de la referencia en el
     histórico del maestro de productos no tiene fecha de actualización en SIESA, su costo nuevo
     (con impuesto saludable si lo trae). Solo gana si es estrictamente mayor
     ([alzas-precios.md](alzas-precios.md)).

   El mayor se redondea hacia arriba y se multiplica por el factor de la familia de la lista:
   **1,004** (0,4 % más) en Generales y Market; **1** en Mayoristas. Desde el
   2026-11-25 BI lo ajusta en [Ajuste de criterios](ajuste-costos.md); esos son los valores por
   defecto. Ese día dejó de existir la familia Salsamentarias: sus listas de SIESA (10X, 10R y
   10S) son Mayoristas, sin factor, como el margen de su canal. La cotización indica de
   dónde salió (`cost_source`: `cotizacion`, `inventario` o `alza`) y trae los valores
   (`quote_cost`, `inventory_cost`, `increase_cost`).
   - **Cotización fuera de rango**: una cotización mayor que **3 veces la mediana del último
     costo** de las instalaciones del ítem es un error de captura en SIESA (por ejemplo, el precio
     de la caja cargado como unidad). No se usa, se muestra (`discarded_quote_cost`) y la línea
     avisa `cotizacion_descartada`.
   - Un costo de **$1 o menos** (bodegas de obsoletos) no cuenta.
   - **Costo en transición** (2026-12-04, BI; regla de Daniel del 2026-12-09): el precio **baja
     una sola vez**, cuando se vende el lote viejo más caro.
     - Se retiene solo si el costo promedio de inventario está más de
       `QUOTATIONS_COST_CONVERGENCE_PCT` (**2 %**) por encima de la cotización. Se comparan los
       costos crudos, sin el factor de la lista.
     - Mientras tanto, el precio óptimo nunca queda por debajo del precio actual: se mantiene, y
       la línea trae `cost_transition: true`.
     - Una subida no se frena, y el precio mínimo sigue siendo el del costo vigente.
     - Sin costo de inventario o sin cotización no hay lote que esperar.
     - Aplica en el Cotizador, Actualización de listas y Listas principales.
     - **Antes del 2026-12-09** también se comparaba con el costo nuevo del último alza
       (`latest_increase_cost`, que se sigue mostrando). Así quedaban retenidas referencias con
       cotización igual al inventario, por un alza vieja ya cargada en SIESA o por un alza con
       ICUI/IBUA frente a costos sin ese impuesto.

     Ejemplo, la 1642: se compró a 5.088 hasta agosto de 2026 y a 2.700 desde entonces. El
     inventario de Bogotá bajó poco a poco (5.087 → 3.985 → 3.067 → 2.768) y la lista 003 se
     bajó seis veces en dos meses (6.230 → … → 3.389). Con la regla se habría quedado en 6.230
     hasta que el inventario llegara a ±2 % de 2.700, y luego habría bajado una vez.
4. **Bodega de la lista** (de la skill; el DWH no tiene la relación lista → bodega):

   | Listas | Bodega 1 | Bodega 2 (congelados y refrigerados) |
   | --- | --- | --- |
   | 001, 1M, 10X | MDE1 | MDE3 |
   | 002, 10T, 10R | OCC1 | OCC16 |
   | 003, 10U, 10S | BTA9 | BTA8 |
   | 004, 11N | CTG1 | CTG15 |
   | 005, 10N | BGA1 | BGA1 |
   | 009, 1DR | BAQ1 | BAQ2 |
   | 35P | URA6 | URA6 |
   | 1 | el mayor entre MDE1, MDE3, MDE4, OCC1, OCC16, OCC14, BTA9, BTA8, BTA20, CTG1, CTG15, CTG14, BGA1, BGA11, BAQ1, BAQ2, BAQ10 | |

   Una lista que no está en la tabla (31A, 62Y…) usa las bodegas del **CO del costo** (paso 1):
   001 → MDE1/MDE3, 002 → OCC1/OCC16, 003 → BTA9/BTA8, 004 → CTG1/CTG15, 005 → BGA1,
   009 → BAQ1/BAQ2. Nacional, o un CO fuera de esa lista (006, 007, 008, 010, 100, 200, 201), toma
   el mayor de las bodegas de la lista 1. Con varios CO se lee el costo de cada uno (a la vez) y
   cada referencia se queda con el mayor. La cabecera dice cuál se usó (`stock_source`: las bodegas
   de un CO, «Nacional: mayor costo entre todas las bodegas» o «Mayor costo entre los C.O. 001,
   003»).
5. **Impuesto**: solo el **impuesto al consumo de licores** (`consumo.producto_impuestos`, llave
   `0011` importados o `0024` nacionales). El valor es el que SIESA tiene en la lista del cliente
   (`precios_lista_vigentes.impoconsumo_valor`); si la lista no lo trae, el del maestro de
   márgenes según la **regional**: **Costa** si alguno de los CO del costo es el `004`; con
   Nacional, la del CO que factura; Nacional para el resto (`regional` en la cabecera). El IVA no
   se muestra ni se suma.
   - Esa es la regional **del impuesto**, solo Costa o Nacional. La regional del CO elegido
     (Antioquia, Oriente…) es otra: viene del maestro de CO (`regional_name` en
     `GET /billing-centers`) y es la que muestra la tarjeta del CO (2026-11-25; antes la
     tarjeta mostraba la del impuesto y un CO de Antioquia u Oriente salía «Nacional»). En la
     plantilla de BI la fila se llama «Regional impuesto licores».
6. **Margen objetivo Listas de Unidad Negocio** (reglas v2, 2026-11-17): el margen óptimo del
   producto en la lista del cliente, igual en el validador y el maestro de apoyos
   (`customer_margin_field`), en este orden:
   1. **Market Apartadó**: factura desde el C.O. `200` (el 201 Market Valledupar no).
   2. **Masivo food**: su vendedor es de un equipo con clase `MASIVO FOOD`
      (`consumo.vendedores.clase_equipo`, copiado al maestro de clientes como
      `sales_team_class`).
   3. **Mayoristas**: canal `MAYORISTAS Y DISTRIBUIDORES`, `SUBDISTRIBUIDOR` o `SALSAMENTARIAS`.
      El margen Salsamentarias se eliminó del maestro el 2026-11-23: esos clientes usan el margen
      Mayoristas.
   4. **Food service** (`margin_list`): cualquier otro canal, o sin cliente.

   Con varias sucursales decide el canal más alto (ver el paso 1; en un grupo empresarial, la
   mayoría). Si el producto no tiene margen Masivo
   food o Market, usa el de Food service. Si un apoyo aplica y trae su propio objetivo
   (`target_margin_pct`, `min_margin_pct` o `list_margin_pct`), manda el del apoyo.
7. **Apoyo**: los apoyos activos (no anulados ni desactivados, sin el origen `Condiciones
   Especiales`) que cubren al cliente y la referencia hoy, con el mismo alcance que en el
   validador. Se aplica el de mayor importe entre los que traen dinero. Un apoyo en revisión o
   restringido a una bodega no se aplica: se lista como candidato con el motivo.
   - **Importe** (reglas v2): el dinero del proveedor por unidad de inventario con la función
     compartida del maestro de apoyos (`unit_amount`): % sobre el costo de la línea, % sobre el
     precio lista (su valor absoluto: costo / (1 − objetivo) × %), $ en costo o en precio lista,
     costo apoyado o margen garantizado. Un valor por caja se divide por la unidad de empaque del
     maestro de productos (vacía = 1).
   - **Precio óptimo con apoyo** = **precio apoyado sugerido** = precio lista − apoyo (antes era el
     objetivo sobre el costo neto).
   - **Precio mínimo**: si el apoyo trae el **margen mínimo autorizado JDH**
     (`supported_margin_pct`), el mínimo es (costo − apoyo) / (1 − ese margen)
     (`support.authorized_margin_pct`); si no, la regla general.
   - Rebates y presupuestos quedan aparte: nunca se aplican.
   - **Inventario** (2026-11-19): cada línea trae `stock_on_hand` (existencia) y
     `stock_available` (`cant_disponible`) **consolidados en las bodegas de los CO del filtro**
     (`cost_centers`), no solo en la bodega del costo.
     - **Uno o varios CO:** la suma de las bodegas vendibles de cada uno
       (`pricing.CENTER_STOCK_WAREHOUSES`: 001 MDE1, MDE3, MDE4; 002 OCC1, OCC16, OCC14; 003
       BTA9, BTA8, BTA20; 004 CTG1, CTG15, CTG14; 005 BGA1, BGA11; 009 BAQ1, BAQ2, BAQ10). Un
       CO con bodegas marcadas suma solo esas.
     - Un CO sin esa fila (Urabá, Valledupar, Yumbo…) se lee por las bodegas que SIESA le pone
       (`co_bodega`).
     - **Nacional** (sin CO): las 17 bodegas principales, cualquiera sea la lista.
     - Las bodegas de obsoletos, tránsito o devoluciones nunca cuentan.
     - Cambiar los CO (`/billing-center`) recalcula las existencias.
   - **Desglose:** `GET /quotations/{id}/stock-breakdown?sku=&sku=` → `{national, label,
     warehouses, centers, stock_at, items: [{sku, on_hand, available, centers: [{code,
     on_hand, available, warehouses: [{warehouse, name, on_hand, available}]}]}]}`.
     - Sin `sku` trae todas las líneas de SIESA (hasta 500).
     - Sirve para el cotizador y para las actualizaciones de lista: el total por referencia
       es el de la línea, y debajo va el detalle por CO y bodega.
8. **Referencias inactivas**: una referencia inactiva en SIESA (`consumo.productos.estado`) se
   muestra marcada (`is_active: false`, `referencia_inactiva`) para reemplazarla. **No sale en el
   Excel ni en el plano**, no cuenta en las líneas cambiadas y no bloquea la confirmación. Se puede
   quitar de la cotización.
9. **Referencias agregadas**: el asesor puede sumar referencias que el cliente no compró
   (`origin: agregado`), una lista pegada o varias elegidas en la búsqueda. Se calculan igual pero
   no tienen último precio, margen actual ni variación. Se conservan al refrescar y se pueden
   quitar. Un cliente sin ventas en la ventana arranca vacío con el aviso `sin_ventas`.
10. **Productos solo para cotización** (`origin: local`): el asesor puede cotizar un producto que
    no existe en SIESA con su descripción, proveedor (opcional), precio antes de IVA e IVA (19, 5
    o 0). La API le da la referencia `LOC-<n>` (1, 2, 3… por cotización; un número no se reusa
    aunque se quite el producto). No tiene costo, objetivo, apoyo, unidad ni categoría, así que la
    regla no lo evalúa: `compliance` vacío, no cuenta en `changed_count`, `below_rule_count` ni
    `below_target_count`. Su precio sí basta para confirmar. **No sale en el Excel ni en el
    plano.** Avisa `producto_local`. Se le cambia o quita el precio con `PUT /lines` (con
    `margin_pct` se omite: no tiene costo), se conserva igual al refrescar (después de las líneas
    reconstruidas) y se puede quitar. Vive solo dentro de su cotización: no pasa a otra cotización
    ni se convierte en una referencia SIESA. Si el producto se crea después en SIESA, se agrega como
    cualquier referencia y se quita el `LOC-<n>`.
11. **Cliente temporal**: un cliente que aún no está en SIESA se cotiza con
    `temporary_customer: {name, legal_name, trade_name?, nit?}` (nombre y razón social
    obligatorios, hasta 120 caracteres) y el CO desde donde se cotiza (`billing_center_code`,
    obligatorio). La cotización arranca **vacía**: sin ventas, sin lista (`price_list_id: null`),
    sin canal y sin vendedor; las referencias que se agregan se cotizan con las bodegas y la
    regional del CO elegido. `customer_name` es el nombre y `customer_nit` el NIT (o `""`). Se
    guarda en la misma cotización. La cartera de ventas no aplica: lo puede crear quien cotiza.
    Solo va por **creación** de lista; un refresco recalcula sus líneas sin leer ventas.

## Oferta al cliente

La cotización también es la oferta que recibe el cliente (`GET /quotations/{id}/offer.xlsx`).
Se arma en `app/modules/quotations/domain/offer.py`, de donde leen la API y el Excel, así nunca
dicen cosas distintas. **Nunca lleva costo, márgenes, apoyos ni datos de la regla.**

- **Vigencia**: `validity_days` (1 a 365; 15 por defecto desde el 2026-11-20, antes 30; las
  ya guardadas conservan la suya) desde `valid_from`, el día en que se fijó
  (hora de Bogotá); `valid_until = valid_from + validity_days`. Se fija al crear y cada vez que
  cambia la vigencia. Las cotizaciones guardadas antes de `0051` quedaron con 30 días desde el día
  en que se crearon.
- **Ajustes** (`PATCH /offer`, en cualquier estado y sin cambiarlo): `conditions` (hasta 20
  textos de 1 a 300 caracteres; se recortan los espacios y se quitan los vacíos),
  `include_seller` (sí por defecto), `quote_quantities` (no por defecto), `include_variation`
  (no por defecto) y `offer_scope`: `changed` (por defecto: las líneas activas con precio nuevo,
  también los productos solo para cotización) o `all` (toda línea activa con precio de oferta).
  Una línea inactiva nunca va.
- **Asesor** (`seller_contact`): el vendedor asignado al cliente (`salesperson_code`) en
  `consumo.vendedores` (`nombre`, `correo` en minúscula, `celular`). Se guarda al crear y al
  refrescar; `null` sin código o sin fila. Las guardadas antes lo traen al refrescar.
- **Precio de oferta** (`offer_price`): el precio nuevo y, si no hay, el último; un producto solo
  para cotización, su precio nuevo. `in_offer` dice si la línea va en la oferta.
- **Cantidades** (`quantity`): unidades de inventario, mayor que cero, hasta dos decimales y
  10.000.000. Se escriben con `PUT /lines`; un lote que solo trae cantidades se acepta en
  cualquier estado (también pendiente de validación), no cambia el estado pero sí sube la versión.
  Se conservan al refrescar, al revalidar y al cambiar de CO.
- **Totales** (`offer_summary`, solo con `quote_quantities`), sobre las líneas de la oferta con
  cantidad, redondeando al peso (mitad hacia arriba):

  ```
  base de la línea     = redondeo(cantidad × precio de oferta)
  IVA de la línea      = redondeo(base × IVA / 100)         (IVA desconocido = 0 %)
  licores de la línea  = redondeo(cantidad × impuesto de licores por unidad)
  subtotal             = Σ bases;  total = subtotal + Σ IVA + Σ licores
  ```

  Los grupos de IVA (`vat_groups`) van de la tarifa más alta a la más baja.
- **Excel** `Cotizacion <Cliente> <AAAA-MM-DD>.xlsx` (nombre en ASCII), hoja `Cotizacion`, para
  quien pueda leer la cotización y en cualquier estado: título «Cotización»; cliente, NIT, canal,
  fecha de emisión y «Válida hasta»; el asesor (nombre, correo, teléfono) si `include_seller` y
  hay `seller_contact`; los ítems de la oferta (`Referencia` —«Por crear» en un producto solo para
  cotización—, `Descripción`, `Unidad`, `Precio sin IVA`, `IVA %`, `Imp. consumo` —el impuesto
  al consumo de licores por unidad, `value_tax_amount`; vacío si no tiene—, `Precio con IVA` =
  precio × (1 + IVA) + impuesto al consumo, redondeado al peso; con `include_variation`,
  `Variación` = `variation_pct`) y, con cantidades, `Cantidad`, `Subtotal`, `IVA` y `Total` más
  los totales por grupo de IVA, subtotal, IVA, impuesto al consumo y total; al final «Condiciones
  de la oferta»: primero «Precios válidos hasta el <fecha larga>» y luego las del asesor.

## Fórmulas

```
costo                 = techo(máx(cotización, inventario)) × factor de la familia
apoyo por unidad      = participación del apoyo sobre el costo × costo
margen sin apoyo      = (precio − costo) / precio
margen con apoyo      = (precio − (costo − apoyo)) / precio
variación             = precio nuevo / último precio − 1
margen mínimo         = margen objetivo − 1 punto
precio mínimo         = techo((costo − apoyo) / (1 − margen mínimo))           en pesos
precio óptimo         = techo((costo − apoyo) / (1 − margen objetivo))         en pesos
precio a un margen m  = techo((costo − apoyo) / (1 − m)), nunca bajo el mínimo si m cumple
```

Los precios nuevos van en **pesos enteros**. Un precio que sale de un margen (el óptimo, el
mínimo, o llevar referencias a un margen) se redondea **siempre hacia arriba**, en todas las
familias, desde el 2026-11-25.
- **Por qué:** antes, en Generales y Mayoristas, iba al peso más cercano. Un margen de 20 % podía
  quedar en 19,99 % y salir con alerta. Por ejemplo, 1.001 / 0,8 = 1.251,25 se volvía 1.251
  (19,98 %); ahora es 1.252 (20,05 %).

## Regla general

Un precio nuevo puede dejar el margen (con apoyo) **como máximo 1 punto por debajo del margen
objetivo**: objetivo 20 % → mínimo 19 %. Exactamente 1 punto todavía cumple.
Es el **umbral de negociación**. Desde el 2026-11-25 lo ajusta BI en
[Ajuste de criterios](ajuste-costos.md); `QUOTATIONS_MAX_POINTS_BELOW_TARGET` (en puntos, por
defecto `1`) es su valor mientras BI no lo cambie. Cada cotización guarda el umbral con el que se
armó (`max_points_below_target`) y lo cambia al refrescarse.

Cada línea con precio nuevo dice su `compliance`:

| Valor | Cuándo |
| --- | --- |
| `cumple` | el margen nuevo alcanza el mínimo |
| `bajo_minimo` | el margen nuevo queda más de 1 punto bajo el objetivo |
| `sin_objetivo` | el producto no tiene margen para el canal y ningún apoyo trae objetivo |
| `sin_costo` | no hay costo: no se puede calcular el margen |

**Alerta bajo objetivo** (`below_target`): el último precio deja el margen, contando el apoyo,
por debajo del mínimo. La línea se resalta para revisarla y actualizarla; si un apoyo la cubre
(el margen con apoyo alcanza el mínimo), no se resalta. La cabecera cuenta cuántas hay
(`below_target_count`).

Guardar precios nunca se bloquea: la línea queda marcada. **Confirmar tampoco**: una referencia
en `bajo_minimo`, `sin_objetivo` o `sin_costo` se confirma y llega a quien valida contada en
`below_rule_count`. Confirmar solo exige al menos una línea activa con precio nuevo, de SIESA o
solo para cotización (un cliente temporal puede tener solo productos locales).

## Cotizar por grupo empresarial

BI, 2026-11-19: además de un cliente, se cotiza un **grupo empresarial completo**
(`customers.business_group`).

- **Buscar:** `GET /quotations/business-groups?q=&scope=mine|all&page=&size=` →
  `{items: [{name, customers, branches}], total, page, size, seller_linked}`.
  - Sigue la misma regla de cartera que `/customers`: un vendedor o supervisor ve los grupos con
    al menos un cliente suyo (o de su equipo).
  - Solo quien ve todos los clientes elige entre `mine` y `all`.
  - `customers` y `branches` cuentan los clientes activos de todo el grupo.
- **Crear:** `POST /quotations {business_group, window_months, ...}` en lugar de
  `customer_nit`; se manda uno solo de NIT, grupo o cliente temporal. Fuera de la cartera es
  403.
- **Cómo se cotiza:**
  - Las sucursales de todos los NIT del grupo deciden por mayoría la lista, el canal y el C.O.,
    con el aviso `listas_distintas` si difieren. `customer_nit` es el NIT con más sucursales
    activas.
  - Las referencias salen de las ventas de **todo el grupo**: la última venta de cada SKU, con
    la misma regla de precio más alto por C.O.
  - Aplican **solo los apoyos generales y los del grupo** (`customer_group`, que la carga por
    grupo deja uno por NIT y aquí cuentan como uno). Un apoyo de un solo NIT del grupo no se
    extiende al grupo.
  - El refresh vuelve a leer el grupo.
- **La cotización** trae `business_group` y `group_customers` (migración `0074`), y
  `customer_name` es el nombre del grupo.
- **La oferta** sale a nombre del grupo: el Excel dice «Grupo empresarial» y cuántos NIT tiene,
  sin NIT.

## Cotizar por sucursal

Daniel, 2026-11-24: un cliente con varias sucursales se cotiza completo o por una de ellas.

- **Elegir:**
  - `GET /quotations/customers/{nit}/branches` →
    `[{branch_id, branch_name, establishment_name, city, channel, salesperson_name, is_active}]`,
    activas primero, con la misma regla de cartera.
  - La UI ofrece «Cotización por sucursal» solo cuando el cliente tiene más de una
    (`active_branch_count` de `/customers`).
- **Crear:** `POST /quotations {customer_nit, customer_branch_id, ...}`. Sin NIT es 422, y una
  sucursal que no es del NIT también.
- **Cómo se cotiza:**
  - Solo esa sucursal decide la lista, el canal, el C.O., el vendedor y la lista de margen.
  - Las referencias salen de sus ventas.
  - Aplican sus apoyos NIT-sucursal.
  - El refresh conserva la sucursal.
- **Jerarquía de apoyos** (ver `docs/apoyos-proveedores.md`):
  - En cada línea, el apoyo de nivel más específico reemplaza a los otros: NIT-sucursal > NIT >
    grupo.
  - En una cotización general (sin sucursal) los apoyos de sucursal no aplican.
  - El que queda fuera sale como candidato: «Hay un apoyo más específico (…)».
- **La cotización** trae `customer_branch_id` (migración `0087`).
- **La oferta** agrega la fila «Sucursal».

## Estados

**Flujo sin bloqueos hasta el cliente** (BI, 2026-11-18 y 2026-11-19):
- Comercial y BI arman la cotización y ven y descargan la oferta en borrador. La regla de margen
  nunca bloquea.
- **La oferta no se envía desde la plataforma:** el comercial descarga su PDF o Excel y se la
  manda al cliente a mano.
- **Actualizar o crear una lista de precios** (`/confirm`) es lo único que pasa por la validación
  de BI. En la UI sale del botón «Continuar proceso».

**La cotización sigue al cliente** (Daniel, 2026-12-10; migración `0115`). Solo aplica a las
cotizaciones de cliente; las actualizaciones de lista siguen igual.
- **Enviar:** el asesor sigue mandando el PDF o el Excel a mano y después lo marca
  (`/send`). Queda `enviada` y guarda `sent_at`, `sent_by` y `send_count`. El seguimiento cuenta
  desde `sent_at`.
  - La `0071` había agregado `enviada` y la `0072` lo quitó (2026-11-19). Ahora vuelve con otro
    sentido: no envía nada, registra cuándo salió.
- **Congelada con el cliente:** enviada, aceptada o rechazada, no cambian sus precios, sus
  líneas, su oferta (condiciones, vigencia, cantidades) ni se refresca. Responde 409: «no se
  edita», o «corrígela» si fue rechazada.
- **Respuesta del cliente** (`/answer`): `aceptada` o `rechazada`, con una nota opcional
  (`customer_response`, `responded_at`, `responded_by`, `response_note`). Mientras siga con el
  cliente, una respuesta equivocada se cambia por el mismo camino.
- **Lista de precios:** solo una `aceptada` va a `/confirm`. Si BI la devuelve, vuelve a
  `aceptada`, no a borrador: la oferta sigue como la aceptó el cliente. Se vuelve a pedir la
  lista o se finaliza.
- **Corregir** (`/correct`): solo desde rechazada pasa a `en_correccion` (Daniel, 2026-12-10).
  Una enviada primero recibe la respuesta del cliente (aceptó, rechazó o sin respuesta). Una
  aceptada no se corrige.
  - Se edita como un borrador y se vuelve a enviar.
  - La respuesta anterior queda registrada hasta el siguiente envío.
  - La limpieza de borradores de 30 días nunca la borra.
- **Finalizar** (`/finish`): desde enviada, aceptada o rechazada pasa a `finalizada`
  (`finished_at`, `finished_by`).
  - Se lee y se descarga, pero no cambia, no se reabre ni se borra.
  - Desde enviada cierra con `customer_response = sin_respuesta` y la nota dice por qué.

| Estado | Etiqueta | Quién | Qué pasa |
| --- | --- | --- | --- |
| `borrador` | Borrador | asesor | edita precios, márgenes y referencias; cualquier cambio la deja aquí; descarga la oferta |
| `enviada` | Enviada al cliente | asesor (`/send`) | precios y oferta congelados; espera la respuesta: aceptó, rechazó o sin respuesta (`/finish`) |
| `aceptada` | Aceptada por el cliente | asesor (`/answer`) | va a la lista (`/confirm`) o se finaliza |
| `rechazada` | Rechazada por el cliente | asesor (`/answer`) | se corrige o se finaliza |
| `en_correccion` | En corrección | asesor (`/correct`) | se edita como un borrador y se vuelve a enviar |
| `finalizada` | Finalizada | asesor (`/finish`) | inmutable; no se borra |
| `pendiente_validacion` | Pendiente de validación | asesor pide la lista (`/confirm`) | queda bloqueada para editar precios; elige actualización o creación y la fecha de activación |
| `pendiente_carga` | Pendiente de carga | BI valida (`/validate`) | da el código de una lista nueva; se liberan el Excel y el plano |
| `cargada` | Cargada | BI marca (`/uploaded`) | los archivos se cargaron en SIESA; guarda `uploaded_by` y `uploaded_at` |

`list_action` / `list_action_label` siguen diciendo si es actualización o creación.
Las cotizaciones que ya estaban pendientes de validación antes de la `0115` nunca se enviaron:
siguen con su comportamiento anterior (cantidades y oferta editables, devolver a borrador).

**Borradores sin enviar** (2026-11-23):
- **Qué se borra:** una cotización de cliente que sigue en borrador y nunca se envió a
  validación (sin `/confirm`, `confirmed_at` vacío) se borra por completo a los 30 días de
  creada, con la tarea diaria `quotations-stale-drafts` (00:15).
- **Qué no se borra:** una que se envió y volvió a borrador, una que se envió al cliente
  (`sent_at`) ni las actualizaciones de lista.
- **Aviso:** el resumen y el detalle traen `deleted_on`, el día en que se borrará, para el
  tooltip de la UI; vale `null` en cualquier otra.

**Call center** (2026-11-23):
- **El área:** se llama `call-center` (`QUOTATIONS_CALL_CENTER_AREA_SLUG`) y la crea la
  migración `0079` con el rol «Operador call center», que gestiona el cotizador. Sus miembros
  cotizan a cualquier cliente: ven el maestro completo, como BI.
- **Qué ve cada uno:** cada operador ve solo las cotizaciones que creó. El líder del área (o su
  responsable) ve las de todos los miembros del área en la lista (`mine=false`) y en el detalle.
  Con `mine=true` ve solo las suyas.
- **Validar:** el call center no valida. La validación sigue en BI.

**Delegación de clientes** (2026-12-21, ver [delegacion-clientes.md](delegacion-clientes.md)):
- **Quién cotiza por delegación:** una persona clasificada con vendedores asignados vigentes
  cotiza a sus clientes como si fueran suyos (solo sus sucursales). Con una clasificación `all`
  cotiza a cualquier cliente, como el call center; en la actualización de listas, solo la cartera
  propia y los vendedores asignados, nunca las listas generales.
- **Qué guarda:** la cotización o la actualización lleva `delegated_seller_codes`, los vendedores
  delegados de sus sucursales. La oferta sigue saliendo a nombre del vendedor del cliente.
- **Quién la ve y la edita:** el reemplazo mientras la delegación sigue; el titular (alguno de
  sus códigos en la columna, también con `mine=true`) y su coordinador siempre. Al terminar la
  delegación el reemplazo solo la lee: los cambios responden 403 «La delegación terminó: la
  cotización pasó a {titular}». BI valida igual.
- **Un vendedor delegado nunca da poderes de coordinador:** `_coordinates`, `_team_made` y el
  `visible_to` del listado usan los códigos propios y del equipo (`base_codes`).
- **Contrato:** `GET /permissions` trae `delegated_sellers` (`{code, name, valid_until}`);
  `/customers` y `/business-groups` aceptan `scope=delegated` (solo los clientes de los
  vendedores asignados hoy); el resumen trae `salesperson_code` y `salesperson_name`; la
  cotización completa trae `delegated_from` (`{code, name}[]` o `null`) y `read_only_reason`
  (el texto de la delegación terminada, o `null`). El 403 «no está en tu cartera» dice qué
  delegación terminó y cuándo, si ese es el motivo.

**Coordinadores y directores de Comercial** (2026-11-23):
- **Coordinador:** un coordinador del maestro comercial (`consumo.supervisores`, rol
  `Coordinador` o `Coordinador y Director`). No necesita un permiso aparte: el maestro le da el
  alcance `team`.
  - Sus vendedores son los activos de su equipo (`consumo.equipos`). Nada se toma del
    `cod_supervisor` de SIESA (2026-11-24).
  - Entra solo por su correo del maestro. Un administrador lo puede vincular o quitar en
    `/ti/administracion/vendedores`. Ver `docs/salespeople.md`.
  - Con `mine=false` ve sus cotizaciones y las de los clientes de sus vendedores
    (`quotations.salesperson_code` dentro del equipo). También abre su detalle.
  - **Lo que crea su equipo** (Daniel, 2026-12-10): ve y edita, con permiso completo, toda
    cotización que creó uno de sus vendedores. Eso incluye las de clientes temporales y las
    vacías, que no tienen vendedor del cliente.
    - Puede editar, enviar, corregir, finalizar, pedir la lista y borrar.
    - Necesita `manage` en el cotizador: la `0116` se lo dio al rol «Coordinador», que antes
      solo tenía `read`. Con eso también cotiza. Un administrador lo puede cambiar en
      `/ti/administracion/permisos`.
    - Cada cotización guarda `creator_seller_codes`: los códigos de vendedor propios de quien
      la creó, sin las cuentas internas.
    - La `0115` llenó las existentes con los vínculos de `salesperson_links` de su creador.
  - Las de clientes de su equipo que creó otra persona (por ejemplo, el call center) solo las
    ve: no las edita.
- **Director:** quien tenga `manage` **por nombre** sobre `comercial-director` en Comercial, o el
  líder o responsable del área. `*` no lo da (`ExplicitGrantPolicy`).
  - Ve todas las cotizaciones de cliente, y además todos los clientes y apoyos (alcance `all`).
  - Solo edita las que creó.
- **`GET /permissions`:** `team_scope` dice qué lista `mine=false`. `all` («Todas») es para
  validadores, moderadores y directores. `assigned` («Mi equipo») es para un coordinador o el
  líder del call center. `null` es para quien solo ve las suyas. `can_see_team` es `true` cuando
  `team_scope` no es nulo.
- **Detalle:** `can_edit` dice si quien pregunta puede cambiar la cotización, sin importar el
  estado: el creador, sus validadores, el coordinador del vendedor que la creó y, en las listas
  principales, quien las gestiona. Vale `false` para quien solo la ve.

**Fecha del alza:** cada línea trae `increase_on`, la fecha de la última alza de precio del
proveedor para ese SKU, si tiene una.

**Fecha de activación vencida** (2026-11-20): SIESA no acepta cargar una fecha pasada.
- Al validar, si `activation_date` ya pasó (hora de Bogotá), se guarda la fecha del día de la validación. Una fecha de hoy o futura no cambia. La respuesta de `/validate` trae la fecha ya corregida.
- Vale para cotizaciones de cliente (actualización o creación) y para actualizaciones de lista.
- Si los archivos se descargan cuando la fecha ya pasó y siguen `pendiente_carga`, el Excel, el plano y el nombre del archivo llevan la fecha de hoy. La fecha guardada no cambia: descargar no es editar.
- Una cotización ya `cargada` descarga con la fecha con que se cargó.
- El impuesto licor hace lo mismo con sus archivos mientras está `pendiente_carga`.
- El staging de listas principales no lo necesita: pide la fecha al descargar y rechaza una pasada.

**Inmutable al cerrar** (2026-11-19): una cotización `pendiente_carga`, `cargada` o
`finalizada` (2026-12-10) no cambia más. Toda edición responde 409, también para BI:
- precios, cantidades, oferta y líneas;
- centro de operación;
- refresh;
- `/confirm`.

Se descargan sus archivos y su oferta. Para volver a cotizar se crea una nueva.
La migración `0052` pasó las `creada` y `actualizada` a `pendiente_carga`.

Quien valida también puede **devolverla** a borrador con una nota (`/return`, `review_note`).
El asesor puede retirarla de la validación por el mismo camino. Validan los miembros del área
`QUOTATIONS_APPROVER_AREA_SLUG` (por defecto `bi`, que lleva las listas de precios) y los
administradores; ellos leen todas las cotizaciones aunque no sean del área comercial.

**Validación desde Actualización de listas** (BI, 2026-11-19): las cotizaciones de cliente
pendientes de validación se ven y se validan también en el módulo `actualizacion-listas`.
- Quien valida actualizaciones de listas (BI con `manage` en `actualizacion-listas`) también lee
  y valida las cotizaciones de cliente: `can_validate` es `true` en
  `GET /quotations/permissions?kind=cotizacion`.
- La UI las lista con `GET /quotations?kind=cotizacion&status=pendiente_validacion` (y
  `pendiente_carga`), y usa las mismas acciones: `/validate`, `/return`, `/uploaded` y los
  archivos.

## Actualización o creación de lista

- **Actualización** (`actualizacion`): los precios se escriben en la **lista que el cliente tiene
  asignada** en SIESA; no se puede escoger otra. Si la lista es compartida, el cambio llega a todos
  sus clientes (`price_list_customers` y el aviso `lista_compartida`).
- **Creación** (`creacion`): se crea una lista nueva. **El código lo da quien valida**, al validar
  (1 a 3 letras o números, libre en SIESA: se consulta `consumo.listas_precios`); el asesor solo
  puede proponer la descripción al confirmar, y quien valida puede cambiarla (por defecto
  `COTIZADOR <cliente>`, en ASCII y mayúsculas, máximo 40). `export_price_list_id` se fija al
  validar.
  - **Códigos libres** (2026-11-19): `GET /quotations/list-codes/available?after=&size=30` →
    `{items, free, used, next_after}`.
    - Lista en orden (dígitos antes que letras) los códigos de 3 caracteres que SIESA no tiene
      y que ninguna creación ya validada tomó (pendiente de carga o cargada). Se pagina con
      `next_after`.
    - `free` y `used` cuentan sobre los 46.656 códigos posibles.
    - Validar con un código ya tomado por otra creación validada es 422, aunque SIESA todavía no
      lo tenga.
- **Lista 1**: un cliente en la lista `1` (GENERAL, unos 28.000 clientes) **siempre va por
  creación**: la lista 1 no se actualiza por este medio (aviso `lista_general`). Igual un
  **cliente temporal**, que no tiene lista en SIESA.
- Asignar la lista nueva al cliente se hace **a mano en SIESA**: el registro `0201` de clientes
  reescribe la sucursal completa (vendedor, cupo, dirección…) y no se automatiza.

La plantilla para cambios masivos (`template.xlsx`, que se subía de vuelta) se retiró: los precios
se gestionan en la plataforma.

**Plantilla de BI** (`lines.xlsx`): solo de consulta, para que quien valida cruce los costos con
SIESA. Trae cada línea con los datos de la tabla y sus costos: el costo más alto, de dónde salió,
el CO del costo, la cotización del proveedor, el costo de inventario y la cotización descartada.
Hoja `Lineas` (una fila por línea) y hoja `Cotizacion` (cliente, lista, CO del costo, bodega,
regional, corte). Solo quien valida la descarga (403 para el resto): lleva costos, que los asesores
no ven. Se escribe con openpyxl en modo de solo escritura (las filas van directo al archivo, sin
fórmulas, validaciones ni formatos condicionales) y en un hilo aparte, para que una cotización
grande no frene la API ni pese al abrirla. La oferta y el Excel de SIESA también se escriben en un
hilo aparte.

## Formato de actualización

Solo las referencias **activas** de SIESA con precio nuevo mayor que cero (nunca un producto
solo para cotización). Precio por **unidad de
inventario**, antes de IVA, en pesos enteros. La unidad es el código SIESA del DWH
(`unidad_inventario_id`, `UNID`).

**Excel** `ACTUALIZACION LISTAS PRECIOS_<correo>.xlsx`, dos hojas, con el formato del Plano del
área: lista como texto (`001`), referencia como número, fecha `AAAAMMDD` como número entero con
formato `0`, precio como número, Calibri Light 10.

| Hoja | Columnas |
| --- | --- |
| `Precios` | `LISTA DE PRECIOS`, `REFERENCIA`, `AAAAMMDD`, `UNIDAD_MEDIDA`, `PRECIO DE LISTA` |
| `Impuestos en valor` | `LISTA DE PRECIOS`, `REFERENCIA`, `AAAAMMDD`, `UNIDAD_MEDIDA`, `LLAVE IMPUESTO`, `VALOR IMPUESTO` (solo licores) |

**Plano SIESA** (Impodatos): ASCII de ancho fijo, cada línea termina en CRLF. Diccionario
oficial en la base de SIESA (`t661_imp_tablas`, `t662_imp_campos`). Numéricos con ceros a la
izquierda; dinero `000000000000000.0000`; alfanuméricos alineados a la izquierda con espacios;
fechas `AAAAMMDD`.

| Registro | Largo | Campos (posición, largo) |
| --- | --- | --- |
| `0000` inicial | 18 | consecutivo (1,7), `0000` (8,4), subtipo `00`, versión `01`, compañía `001` |
| `0112` lista de precios, versión 01 (solo creación) | 101 | consecutivo, `0112`, `00`, `01`, `001`, actualiza `0` (19,1: crea, no toca una existente), código (20,3), descripción (23,40), moneda `COP` (63,3), tipo `1` (66), impuesto `0` y precio sugerido `0` (67–68), lista base en blanco (69,3), factor base en ceros (72,20), precisión base `0000.0000` (92,9), aplica ítem base `0` (101) |
| `0126` precio, versión 03 | 254 | consecutivo, `0126`, `00`, `03`, `001`, actualiza `1` (19,1), lista (20,3), ítem `0000000` (23,7), referencia (30,50), barras (80,20), extensión 1 (100,20), extensión 2 (120,20), activación (140,8), inactivación en blanco (148,8), promoción `00000000` (156,8), unidad (164,4), precio (168,20), mínimo (188,20), máximo (208,20), sugerido (228,20), puntos `0000000` (248,7) |
| `0127` impuesto en valor, versión 03 | 175 | igual hasta extensión 2, activación (140,8), unidad (148,4), llave de impuesto (152,4: `0011`/`0024`), valor (156,20) |
| `9999` final | 18 | consecutivo, `9999`, `00`, `01`, `001` |

Una lista nueva lleva su `0112` justo después del `0000`; después van sus `0126` y `0127`. El
archivo se descarga como `precios-lista<lista>-<NIT>-<AAAAMMDD>.txt`. El archivo de ejemplo
`193257H10M2requerimientos@jdh.com.co.txt` es la prueba dorada del `0126`/`0127`; el `0112` se
probó contra el ejemplo que armó el agente del DWH desde el diccionario. Falta cargar uno de cada
uno en el ambiente de pruebas de SIESA.

## API (`/api/v1/quotations`)

Leer exige ser administrador, miembro del área comercial (`QUOTATIONS_MANAGER_AREA_SLUG`) o del
área que valida (`QUOTATIONS_APPROVER_AREA_SLUG`). Cotizan las dos áreas: quien gestiona el
cotizador en Comercial o en BI. BI y los administradores tienen el módulo completo: editan
(refrescar, precios, agregar referencias, CO, confirmar) y borran cualquier cotización.
Comercial, solo las que creó. Validar y marcar como cargada, solo quien valida.

Qué cotizaciones ve cada uno: quien valida (BI y administradores) y los moderadores ven todas; el
resto, también supervisores y líderes de Comercial, solo las que creó. `GET /quotations` les
ignora `mine=false` y `GET /quotations/{id}` responde 403 con una ajena. `created_by` (correo)
dice quién la creó. `/permissions` y `/rules` están abiertas. Las operaciones que leen el DWH (crear,
refrescar, agregar, confirmar una creación, «mis clientes») responden 503 si no está disponible.
Decimales en texto; márgenes y variación como fracción (`0.18` = 18 %).

| Método y ruta | Uso |
| --- | --- |
| `GET /quotations/permissions` | `{can_manage, can_validate, seller_linked, seller}` |
| `GET /quotations/rules` | Reglas vigentes por secciones (`precio`, `margen`, `regla`, `formato`) |
| `GET /quotations/customers` | Clientes para cotizar: `scope=mine` (defecto) o `all`, `q`, `page`, `size` (≤ 100) |
| `POST /quotations` | `{customer_nit, window_months: 6 \| 12, validity_days?: 1..365 (15), billing_center_code?, with_history?: true}` (`with_history: false` empieza vacía) o, para un cliente temporal, `{temporary_customer: {name, legal_name, trade_name?, nit?}, billing_center_code, window_months?, validity_days?}` → 201 con la cotización (borrador). 422 si llegan los dos, ninguno, falta el CO del cliente temporal o el CO no existe |
| `GET /quotations/billing-centers` | `[{code, name, regional, regional_label, regional_code, regional_name, warehouses: [{code, name, classification: BP \| BSP \| PROMO, classification_label}]}]`: los CO activos del maestro `centros-operacion` (`consumo.centros_operacion`), por código; `regional` es la del impuesto de licores (`costa` para `004`) y `regional_name` la regional del CO en el maestro (`desc_regional`: Antioquia, Oriente…); `warehouses`, las bodegas principales, de solicitudes puntuales y promocionales activas de cada CO (`consumo.bodegas`), vacío si no tiene o si el maestro no responde (sus vistas se recrean hacia las 07:30) |
| `GET /quotations` | `mine` (defecto `true`; quien valida usa `mine=false`), `status` (`borrador`, `enviada`, `aceptada`, `rechazada`, `en_correccion`, `finalizada`, `pendiente_validacion`, `pendiente_carga`, `cargada`), `customer_nit`, `q`, `page`, `size`. Cada fila trae `sent_at`, `send_count`, `customer_response`/`customer_response_label`, `responded_at`, `finished_at` |
| `GET /quotations/{id}` | Cotización completa |
| `PUT /quotations/{id}/lines` | `{version, lines: [{sku, new_price?, margin_pct?, quantity?}]}`. `quantity` (texto o número; `null` la quita) va sola o con `new_price`, nunca con `margin_pct`. Un lote con **solo** cantidades se acepta en cualquier estado, no cambia el estado y sube la versión; uno que toca precios sigue las reglas de siempre. `new_price: null` quita el precio; `margin_pct` (fracción) le pone a esa referencia el precio de ese margen: así se lleva una **selección** a un margen estándar. Las que no se pueden calcular (sin costo, o un producto solo para cotización) vuelven en `skipped: [{sku, reason}]`; 422 si ninguna. 409 por versión o si está pendiente de validación |
| `POST /quotations/{id}/lines` | Pegar una lista o enviar una selección múltiple: `{version, text}` y/o `{skus: [...]}`; hasta 500. Devuelve `import_result: {added, revalidated, not_found, inactive, repeated}`. Una referencia `LOC-<n>` no se busca en SIESA: va en `not_found` |
| `POST /quotations/{id}/local-lines` | Producto solo para cotización: `{version, description, supplier_name?, price, vat_pct}`. `description` de 1 a 120 caracteres (se recortan los espacios), `supplier_name` opcional hasta 120, `price` (texto o número) en pesos enteros mayor que cero antes de IVA, `vat_pct` 19, 5 o 0. Devuelve la cotización con la línea `LOC-<n>` al final. Mismos permisos y estados que agregar referencias: 409 por versión o si está pendiente de validación; 422 con `detail` en español si un campo no sirve |
| `DELETE /quotations/{id}/lines/{sku}?version=N` | Quita una referencia **agregada**, **inactiva** o **solo para cotización** |
| `POST /quotations/{id}/lines/remove` | Quitar la **selección múltiple** (2026-12-07): `{version, skus: [...]}`, hasta 10.000. Quita cualquier referencia, también una activa del histórico o de la lista (una que ya no se va a vender, una sin existencias). Las de SIESA quedan en `excluded_skus` y un refresco no las vuelve a traer, ni desde las ventas ni desde la lista; agregarla otra vez lo levanta. Un producto solo para cotización simplemente sale. Se ignoran las referencias que la cotización no tiene. Vuelve a borrador y sube la versión. 422 si no llega ninguna, ninguna está en la cotización o una actualización de listas quedaría vacía; 409 por versión o si está pendiente de validación |
| `PATCH /quotations/{id}/offer` | `{version, validity_days?, conditions?, include_seller?, quote_quantities?, offer_scope?: changed \| all, include_variation?}`: solo cambian las llaves enviadas (`null` deja el valor). En borrador o en corrección (y en una pendiente de validación anterior a la `0115`), sin cambiar el estado; 409 si está cerrada o con el cliente (enviada, aceptada, rechazada). Sube la versión; 409 por versión. Una vigencia nueva empieza hoy |
| `GET /quotations/{id}/offer.xlsx` | La oferta para el cliente, en cualquier estado, para quien puede leer la cotización |
| `PATCH /quotations/{id}/billing-center` | `{version, national: true}` (Nacional) o `{version, cost_centers: [...], cost_warehouse_groups?: [{center_code, classification: BP \| BSP \| PROMO}]}` (uno o varios CO, y si se quiere grupos de bodegas de esos CO; `cost_warehouses` una por una sigue sirviendo si forman grupos completos, y `billing_center_code` para un CO): fija el CO del costo (`manual`) y recalcula regional, bodegas, costo, impuesto de licores, objetivo, mínimo, óptimo, márgenes, cumplimiento y existencias de cada línea; conserva precios nuevos, cantidades y productos locales. Mismas reglas que `/refresh` (vuelve a borrador; 409 por versión o pendiente de validación). 422 si un CO no existe o está inactivo, si llega Nacional con CO o bodegas, ninguno de los dos, una bodega que no es BP/BSP ni promocional de los CO elegidos, un grupo que el CO no tiene o bodegas que dejan un grupo a medias |
| `POST /quotations/{id}/refresh` | `{version}`: reconstruye desde el DWH conservando los precios nuevos y el CO del costo elegido; los productos solo para cotización quedan iguales, al final. Un cliente temporal no tiene ventas: se recalculan sus líneas |
| `POST /quotations/{id}/send` | `{version}`: de `borrador` o `en_correccion` a `enviada` (el asesor ya mandó el PDF o el Excel). Guarda `sent_at`, `sent_by`, suma `send_count` y limpia la respuesta anterior. 422 si la oferta no tiene ninguna línea con precio o es una actualización de lista; 409 por versión o desde otro estado |
| `POST /quotations/{id}/answer` | `{version, answer: aceptada \| rechazada, note?}` (nota hasta 1000): desde `enviada`, `aceptada` o `rechazada`. 409 desde otro estado |
| `POST /quotations/{id}/correct` | `{version}`: solo de `rechazada` a `en_correccion`; 409 desde otro estado |
| `POST /quotations/{id}/customer` | `{version, customer_nit, customer_branch_id?}`: una cotización de cliente temporal, en `borrador` o `en_correccion`, toma su cliente de SIESA (2026-12-10). Le pone la lista, el canal, el vendedor y la acción de lista del cliente, y vuelve a calcular las líneas como el refresco de una cotización vacía: trae la última venta de esas referencias si el cliente las compró en la ventana (2026-12-22), y conserva los precios, las cantidades, los productos locales y el CO elegido. Deja de ser temporal. Errores: 404 si el cliente no existe; 403 fuera de la cartera; 422 si no es de cliente temporal; 409 por versión o si ya se envió |
| `POST /quotations/{id}/finish` | `{version, note?}`: de `enviada`, `aceptada` o `rechazada` a `finalizada`. Desde `enviada` cierra `sin_respuesta` con la nota; desde las otras la nota da 422 (va con la respuesta). Después no cambia ni se borra (`DELETE` responde 409) |
| `POST /quotations/{id}/confirm` | `{version, list_action?, new_list_name?, activation_date?, price_list_id?}` → `pendiente_validacion`. Una cotización de cliente solo desde `aceptada` (409 desde otro estado); una actualización de lista, desde borrador. La regla no bloquea; 422 si no hay ninguna línea activa con precio nuevo, si la lista 1 o un cliente temporal se quiere actualizar, o la fecha es anterior a hoy. `price_list_id` es la lista que se actualiza cuando las sucursales del NIT tienen varias (2026-12-24): sin él, 422 `elige_lista` con `price_lists` (sin la lista 1); con una que no es de sus sucursales, 422. Queda en `export_price_list_id` y se borra si BI devuelve la cotización. No aplica por sucursal ni por grupo |
| `POST /quotations/{id}/return` | `{version, note}` → `borrador`, o `aceptada` si el cliente la había aceptado. Quien valida debe escribir la nota |
| `POST /quotations/{id}/validate` | `{version, price_list_id?, new_list_name?}` → `pendiente_carga`. Solo quien valida. Para `creacion`, `price_list_id` es obligatorio (1 a 3 letras o números, que no exista en SIESA); fija `export_price_list_id` |
| `POST /quotations/{id}/uploaded` | `{version}`: de `pendiente_carga` a `cargada`, con `uploaded_by` y `uploaded_at`. Solo quien valida (403); 409 desde otro estado. Avisa a quien la creó o la envió (2026-12-23) |
| `GET /quotations/to-load/file.xlsx\|txt`, `POST /quotations/to-load/uploaded` | Un solo archivo con varias pendientes de carga, y marcarlas juntas (ver [Actualización de listas](actualizacion-listas.md#flujo-de-validación)) |
| `GET /quotations/{id}/export.xlsx` | El Excel (solo `pendiente_carga`/`cargada`; si no, 409) |
| `GET /quotations/{id}/export.txt` | El plano SIESA (solo `pendiente_carga`/`cargada`; si no, 409) |
| `GET /quotations/{id}/lines.xlsx` | La plantilla de BI: cada línea con sus costos (también el alza pendiente), en cualquier estado. Solo quien valida (403 para el resto) |
| `GET /quotations/{id}/cost-centers/compare?codes=001&codes=003&groups=001:BSP` | `{highest}`: el CO que más cuesta para las referencias de la cotización (mayor suma de costos unitarios), cada uno con sus grupos de bodegas marcados (`groups`, `C.O.:grupo`, opcional; `warehouses` una por una si forman grupos completos), o `null` si empatan o la lista tiene bodegas propias y no se marcó ninguna. Para quien lee la cotización: sin montos. 422 con menos de dos CO, uno inexistente, un grupo mal escrito o fuera de ellos |
| `DELETE /quotations/{id}` | 204. Quien la creó o un administrador |

**Resumen** (lista): `id, customer_nit, customer_name, channel, price_list_id, window_months,
status, status_label, list_action, list_action_label, export_price_list_id, line_count,
changed_count, below_rule_count, below_target_count, created_by, created_at, updated_at,
confirmed_at, validated_at, uploaded_at, uploaded_by, version, validity_days, valid_from,
valid_until, is_temporary_customer, temporary_customer: {name, legal_name, trade_name, nit} | null`
(fechas `AAAA-MM-DD`). `price_list_id` es `null` en un cliente temporal.

**Cotización completa**: el resumen más `channel_code, price_list_name, price_list_customers,
billing_center_code, billing_center_name, cost_centers (vacío = Nacional), cost_warehouses
(bodegas marcadas dentro de los CO, en el orden de los CO: el desglose de los grupos),
cost_warehouse_groups: [{center_code, classification, classification_label}] (los grupos
marcados, lo que muestra la pantalla; vacío si se marcaron una por una antes del 2026-11-25),
centers_set_cost,
with_history,
billing_center_source: auto | manual, regional,
regional_label, price_family, price_family_label, stock_source, salesperson_code,
salesperson_name, built_at, cost_cut_date, activation_date, new_list_name,
max_points_below_target, warnings: [{code, label}], confirmed_by, validated_by, review_note,
updated_by, conditions, include_seller, quote_quantities, offer_scope, include_variation,
seller_contact: {code, name, email, phone} | null, offer_summary: {item_count, subtotal,
vat_groups: [{vat_pct, base, vat}], liquor_tax, total} | null` y `lines`.

**Línea**:

| Campo | |
| --- | --- |
| `sku`, `description`, `unit`, `pack_factor` | referencia, descripción, unidad de inventario y empaque |
| `category` | categoría del producto en SIESA (`consumo.productos.categoria`); `null` si no se conoce y en un producto solo para cotización. Si una línea de SIESA no la tiene (guardada antes de `0050`), se busca al leer la cotización, en una sola consulta a `consumo.productos`, y se guarda en la línea sin subir la versión ni `updated_at`; una referencia sin fila o sin categoría queda marcada como buscada (sale `null`) y no se vuelve a buscar. Si el DWH no responde, la lectura sale igual con `null` |
| `vat_pct` | IVA de venta en puntos (`19` = 19 %); en un producto solo para cotización, el que escribió el asesor |
| `is_active` | `false` si está inactiva en SIESA: se muestra para reemplazarla y no se exporta |
| `supplier_code`, `supplier_name` | proveedor comercial |
| `last_price`, `last_gross_price`, `last_discount_pct`, `last_sale_date`, `last_document`, `last_sale_unit`, `last_quantity`, `sales_in_window` | último precio y su venta |
| `list_price` | precio vigente de la lista del cliente, por unidad de inventario |
| `value_tax_key`, `value_tax_name`, `value_tax_amount` | impuesto de licores por unidad, según la lista o la regional |
| `cost`, `cost_source`, `cost_source_label` | costo de la regla y de dónde salió |
| `quote_cost`, `inventory_cost`, `discarded_quote_cost` | la cotización usada, el inventario de la bodega y la cotización descartada por fuera de rango |
| `cost_center` | el CO cuyas bodegas dieron el costo; `null` con Nacional o con una lista de bodegas fijas |
| `increase_cost` | costo nuevo de un alza que SIESA aún no tiene, el tercer valor que se compara |
| `target_margin_pct`, `margin_basis`, `min_margin_pct` | objetivo y mínimo permitido |
| `min_price`, `optimal_price` | precio mínimo que cumple la regla y precio al margen objetivo |
| `below_target` | el último precio deja el margen bajo el mínimo (alerta) |
| `support`, `support_candidates` | apoyo aplicado y los que no se aplicaron |
| `current_margin_pct`, `current_margin_with_support_pct` | margen del último precio sin y con apoyo |
| `new_price`, `new_margin_pct`, `new_margin_with_support_pct`, `variation_pct`, `compliance` | el ajuste del asesor; en un producto solo para cotización solo `new_price` (el resto `null`) |
| `price_with_taxes` | precio nuevo (o último) más el impuesto de licores, sin IVA |
| `problems`, `problem_labels` | `sin_costo`, `sin_margen_objetivo`, `producto_no_sincronizado`, `apoyo_condicionado`, `apoyo_en_revision`, `apoyo_fuera_bodega`, `referencia_inactiva`, `cotizacion_descartada`, `producto_local` |
| `origin`, `origin_label` | `historico` (Histórico), `agregado` (Agregado) o `local` (Solo cotización) |
| `quantity` | unidades de inventario que llevaría el cliente, o `null` |
| `offer_price`, `in_offer` | precio de oferta y si la línea va en la oferta (según `offer_scope`) |

Un producto solo para cotización trae `sku` `LOC-<n>`, `origin: local`, `description`,
`supplier_name` y `vat_pct` como se enviaron, `new_price`, `is_active: true`,
`problems: ["producto_local"]`, `support_candidates: []`, `sales_in_window: 0`,
`below_target: false` y `null` en `supplier_code`, `unit`, `pack_factor`, `category`, los `last_*`,
`list_price`, el impuesto, el costo, el objetivo, los márgenes, los precios mínimo y óptimo, el
apoyo, `variation_pct` y `compliance`.

Avisos de la cotización (`warnings`): `sin_canal`, `cliente_inactivo`, `listas_distintas`,
`canales_distintos`,
`co_distintos`, `lista_compartida`, `sin_lista`, `sin_ventas`, `lista_general`.

## Configuración

| Variable | Defecto | Uso |
| --- | --- | --- |
| `QUOTATIONS_MANAGER_AREA_SLUG` | `comercial` | quién cotiza (además de BI) |
| `QUOTATIONS_APPROVER_AREA_SLUG` | `bi` | quién valida; también cotiza |
| `QUOTATIONS_MAX_POINTS_BELOW_TARGET` | `1` | puntos bajo el objetivo que se toleran, mientras BI no fije el umbral en [Ajuste de criterios](ajuste-costos.md) |
| `QUOTATIONS_MAX_LINES` | `3000` | referencias máximas por cotización |
| `QUOTATIONS_SIESA_COMPANY` | `001` | compañía del plano |
| `QUOTATIONS_DWH_TIMEOUT_SECONDS` | `30` | segundos por consulta al DWH del cotizador |
| `QUOTATIONS_DWH_SALES_TIMEOUT_SECONDS` | `90` | segundos para el histórico de ventas del cliente o grupo al armar o refrescar (con el caché frío un cliente de muchas sucursales pasaba de 30 s; el reintento cargaba de inmediato) |

El usuario del DWH debe leer en `consumo`: `ventas`, `clientes`, `productos`,
`producto_impuestos`, `inventario_fecha`, `cotizaciones_proveedores`, `precios_lista_vigentes`,
`listas_precios`, `vendedores` y `centros_operacion` (`svc_bi` sí; el rol `dir_comercial` no
alcanza).

El histórico de un cliente con cientos de sucursales tarda de 1 a 6 segundos y, con el DWH
ocupado, hasta 27. Por eso el cotizador tiene su propio tiempo límite; `DataProviderConnection.fetch`
acepta `timeout` por consulta. La consulta de costo (cotización e inventario de N referencias en
una sola ida) tarda unos 100 ms para 8 referencias y 1,4 s para una lista completa de 3.000.

## Validación (2026-11-03, segunda entrega)

Contra el DWH real y una copia de la base local migrada a `0038_quotation_review`:

| Cliente | Lista / CO | Resultado |
| --- | --- | --- |
| Distribuidora, 119 referencias | `10U` / 003 | Bodega BTA9/BTA8 por la lista, familia Mayoristas (sin factor). Costo de cotización en 111 líneas e inventario en 8; 57 con alerta bajo objetivo. Se armó en 1,2 s. Al agregar 1081 (Lactalis) la cotización de la sucursal 003 da 13.104, como verificó el agente del DWH |
| Colegio, 678 referencias | `87Q` / 002 (mayoría de sucursales) | Bodega OCC1/OCC16 por el CO; 12779 Kit Kat con la cotización de 80.552 descartada y el costo del inventario (2.780) |
| Restaurante en la Costa, 244 referencias | `27X` / 004 | Regional Costa: 18973 con 4.144 y 21700 con 49.728 (Nacional: 4.036 y 48.432) |
| Mayorista en la lista 1, 104 referencias | `1` / 009 | Creación obligatoria (actualizar la lista 1 da 422; el código `1M` existe y da 422). Margen 25 % a toda la selección en 135 ms; confirmada como `C97`, validada → `creada`; plano 18/101/254… con el `0112` primero |

## Pendiente de definir con el negocio

1. Si el objetivo de un apoyo debe mandar sobre el margen del producto (hoy sí, como en el
   validador).
2. Qué hacer con referencias sin margen para el canal (hoy se confirman marcadas y decide quien
   valida).
3. Apoyos con cantidad mínima: la cotización no tiene cantidades; hoy se aplican y se advierte.
4. Vínculo asesor ↔ vendedor: solo por correo. La cartera es una sugerencia, no un bloqueo.
5. **CO sin bodega definida** (006 Yumbo, 007 Urabá, 008 Valledupar, 010 Quindío, 100, 200, 201):
   hoy toman el mayor de las bodegas de la lista 1. ¿Valledupar (008, 201) paga el impuesto de
   licores de la Costa? Hoy solo el CO 004.
6. **Código de las listas nuevas**: hoy lo escribe quien valida. El agente del DWH propone
   reservar `C01`–`C99` (sin uso hoy) para las que crea el cotizador.
7. **Estado Bloqueado**: SIESA tiene Activo/Inactivo/Bloqueado, pero `consumo.productos.estado`
   reduce el bloqueado a `I` (hoy 11 ítems). Si se quiere distinguir, pedir `estado_siesa` en el DWH.
8. **Alzas de precio** (Acumulado de alzas en Drive, el «Costo Final» de la skill): no está en el
   DWH, así que el costo del cotizador no las incluye.
9. Confirmar con el área que **BI** es quien valida y que el factor **1,004** aplica a todas las
   listas que no son mayoristas.
10. Carga directa a SIESA por webservice (la conexión del DWH es de solo lectura) y asignación
    automática de la lista nueva al cliente (`0201`).
