# Nivel de servicio (Abastecimiento)

El tablero de nivel de servicio de Power BI pasa a la plataforma. La base son las líneas de los
pedidos de venta que SIESA cerró como **Cumplido**. Una línea queda **pendiente** cuando se pidió
algo que no se despachó.

El módulo tiene dos vistas en el área `abastecimiento`:

| Clave | Vista | `read` | `manage` |
| --- | --- | --- | --- |
| `pendientes-pedidos` | Pendientes de pedidos | detalle de líneas con KPIs, opciones, tablero, desgloses, Pareto, ABCD y motivos | asignar motivos (uno o en bloque), CRUD de motivos, recalcular la ABCD |
| `nivel-servicio` | Nivel de servicio | tablero, desgloses, Pareto, ABCD y motivos; no ve el detalle de líneas | — |

- Las dos claves abren también los buscadores de `/commercial/*`: clientes y proveedores para los
  filtros.
- `GET /service-level/permissions` es abierto. Responde `modules[clave] = {can_read, can_manage}`
  y `can_manage`, que indica si el usuario gestiona los pendientes.
- Después de desplegar, un administrador concede `read` o `manage` rol por rol en
  `/ti/administracion/permisos`. El líder del área ya lo tiene por `*`.

## De dónde salen los datos

- **Origen:** `consumo.pedidos_venta_lineas` (DWH PR #164). Trae una fila por línea t431 de pedidos
  desde 2024, construida por la secuencia `cartera_pedidos` (lun-sáb 11:50). La API lee solo
  `estado_codigo = 4` (Cumplido) y solo los documentos **PV** y **PVR**
  (`SERVICE_LEVEL_DOCUMENT_TYPES`); los **OR** quedan por fuera (2026-11-30). Un mes entero
  (unas 190.000 líneas) se lee en unos 25 s.
  - Las cantidades van en unidad base.
  - `cant_pendiente` = pedida − remisionada.
  - `valor_subtotal` es bruto − descuentos, sin impuestos.
  - `valor_pendiente` es la parte del subtotal que no se despachó.
  - **Solo líneas en estado 4** (`estado_linea_codigo = 4`, 2026-12-03). En SIESA un pedido
    cumplido no tiene líneas en estado 0 a 3: de junio a noviembre de 2026 hubo 0 de 1,13 M
    líneas. Las que muestra la vista son líneas que el usuario **borró del pedido**, muchas veces
    para volver a digitar la misma referencia con otra cantidad. Siguen ahí porque el staging de
    t431 del DWH nunca retira filas. Antes se contaban, y eso causaba cuatro errores:
    - cantidades duplicadas;
    - pedidos completos que aparecían 100 % faltantes;
    - líneas «sin motivo»;
    - del 35 al 45 % del valor pendiente desde septiembre.
  - La migración `0103` olvida los meses copiados desde junio de 2026, y el job los vuelve a
    leer con el filtro nuevo.
    - Una línea fantasma sin motivo se borra.
    - Una con motivo queda anulada y fuera de todas las cifras.
  - La corrección de fondo, que el DWH deje de publicar las líneas borradas, va en el DWH.
- **Job `service-level-sync`:** corre después de `cartera_pedidos`.
  - Cada corrida relee `SERVICE_LEVEL_SYNC_DAYS` (45) días, la misma ventana que relee el DWH.
  - **Histórico:** los meses anteriores a esa ventana se copian enteros una sola vez, del más
    reciente hacia atrás, `SERVICE_LEVEL_BACKFILL_MONTHS` (6) por corrida, hasta
    `SERVICE_LEVEL_START_DATE` (2024-01-01). Los meses copiados quedan en `service_level_months`;
    el reporte del job dice cuáles copió (`months`) y cuántos faltan (`months_missing`). Lanzar
    el job a mano varias veces adelanta el histórico.
  - **Lo que no vuelve a llegar:**
    - una línea que ya no llega se borra;
    - si tiene motivo, se marca anulada y sale de todas las cifras;
    - una lectura vacía no toca nada.
  - Mientras la vista no exista, el job no hace nada y lo informa en `skipped`.
- **Tablas de la plataforma:**
  - `service_level_lines`: la copia de las líneas.
  - `service_level_line_reasons`: el motivo de cada línea, aparte para que el sync no lo pise.
  - `service_level_reasons`: el catálogo, sembrado con los 46 motivos de `Motivos.xlsx`.
  - `service_level_classes` y `service_level_class_runs`: la ABCD y cada cálculo.
  - `service_level_months`: los meses ya copiados enteros.
  - `service_level_reason_uploads`: cada carga del libro del área y su reporte (el archivo no se
    guarda).

## Fecha del periodo: el día del cumplido (2026-12-02)

El periodo, los KPIs, la serie día a día, las opciones y la ABCD van por la **fecha en que SIESA
cerró el pedido como Cumplido** (`fecha_cumplido`, guardada en `fulfilled_on`), no por la fecha
del pedido. La razón es que un pedido montado hoy puede despacharse días después o el mes
siguiente: en octubre de 2026, el 4 % de las líneas se cumplió en el mes siguiente al pedido, y el
caso más largo fue de 47 días.

- Cada línea trae las dos fechas: `order_date` (del pedido) y `fulfilled_on` (del cumplido).
- El orden `date` va por el cumplido; `order_date` ordena por la fecha del pedido.
- El job sigue leyendo el DWH por fecha del pedido, que es el índice de la vista y su ventana de
  45 días. Un pedido entra a la copia cuando se cumple, con su fecha de cumplido.
- La migración `0102` llenó `fulfilled_on` con la fecha del pedido y olvidó los meses copiados.
  Así el job los vuelve a leer completos con la fecha real, 6 por corrida; los motivos se
  conservan. Mientras termina, los meses que aún no se releen cuentan por la fecha del pedido.
- La carga del libro del área sigue cruzando por documento y referencia; su «Fecha» solo sirve
  para el resumen por mes.

## KPIs

Todos los KPIs se calculan sobre las líneas del filtro, por fecha del cumplido. Se devuelven como
fracción: `0.995` es 99,5 %, y `null` cuando no se pidió nada.

| KPI | Cálculo |
| --- | --- |
| NS Pedidos | 1 − pedidos con alguna línea pendiente / pedidos |
| NS Líneas | 1 − líneas pendientes / líneas |
| NS Cantidad | 1 − cantidad pendiente / cantidad pedida |
| NS Valor | 1 − valor pendiente / valor pedido |
| NS Total | (NS Valor + NS Cantidad + NS Líneas) × 30 % + NS Pedidos × 10 % |

`value_served` (valor facturado) es el valor pedido menos el pendiente. El cálculo cuadra con las
dos capturas del tablero (99,7 % y 93,2 %), como se ve en `tests/modules/service_level/test_rules.py`.

**Colores:** verde por encima de 96 % y ámbar desde 90 %; por debajo, rojo
(`SERVICE_LEVEL_BANDS`). Las respuestas traen `bands`.

## Clasificación ABCD

- **Qué se ordena:** el valor solicitado de los `SERVICE_LEVEL_ABCD_MONTHS` (2) meses cerrados
  anteriores. Los productos se ordenan dentro de cada C.O. y los clientes por NIT.
- **Cómo se asigna la clase:** de mayor a menor, con el acumulado. A ≤ 80 %, B ≤ 95 %, C ≤ 99 %
  y D por encima (`SERVICE_LEVEL_ABCD_CUTS`).
- **Qué se guarda:** solo el resultado; cada cálculo reemplaza la tabla completa.
- **Cuándo se recalcula:** el job lo hace al cambiar de mes. `POST /classes/recompute` lo hace a
  demanda.
- Un ítem que el último cálculo no alcanzó (no se pidió en esos meses) es **D** (2026-11-30): no
  hay «sin clasificar».

## Clasificación MTS / MTO (2026-12-18)

Cada producto en cada C.O. es **MTS** (bajo inventario) o **MTO** (bajo pedido o encargo).

1. **«TALLER»:** si la descripción corta del ítem (`consumo.productos.descripcion_corta`) termina
   en «TALLER», es MTO, venda lo que venda. En SIESA la palabra viene pegada al código
   (`…31712324TALLER`), así que la regla mira el final del texto, no la última palabra (536
   productos el 2026-12-18).
2. **Frecuencia de ventas:** meses con venta neta (unidades > 0, `consumo.ventas`, C.O. del
   documento) en los **4 meses cerrados** ÷ 4. Más de 50 % (3 o 4 meses) es MTS; 50 % o menos (0
   a 2 meses) es MTO. Un producto sin ventas en el C.O. es MTO.

- **Ventana:** el mes anterior y los tres antes (decisión del usuario, 2026-12-18: el mes en curso
  no cuenta porque al empezar el mes volvería MTO a productos que sí rotan).
- **Cuándo se recalcula:** el job `service-level-sync`, al cambiar de mes. Si el DWH no trae
  ventas, se conserva la clasificación anterior.
- **Qué se guarda:** solo los productos con ventas (`service_level_supply_types`). Los que no
  están son MTO.
- Con agosto a noviembre de 2026: 14.478 productos por C.O., 8.924 MTS.

## Motivos automáticos (2026-12-07, ampliados el 2026-12-18)

Una línea pendiente a la que nadie le puso motivo toma sola el **primero** de estos que aplique
(orden decidido por el usuario el 2026-12-18):

| # | Regla | Motivo | `assigned_by` |
| --- | --- | --- | --- |
| 1 | Vendida a **$1 o menos por unidad** (valor subtotal ≤ $1 × cantidad pedida) | PROMOCIONAL | «Automático: valor unitario ≤ $1» |
| 2 | Nivel de servicio de proveedores tiene, para el **mismo producto, C.O. y mes**, uno de estos motivos (de incumplimiento o de faltante, en este orden): | | «Automático: NS proveedores» |
| | AGOTADO | AGOTADO PROVEEDOR | |
| | INCUMPLIDO | INCUMPLIMIENTO TIEMPO DE ENTREGA (PROV) | |
| | BLOQUEO POR CARTERA | PAGO PROVEEDOR | |
| | DESCODIFICADO | DESCODIFICADO | |
| | BAJO PEDIDO | PENDIENTE POR ENCARGO (MTO) | |
| 3 | El producto es **MTO** en el C.O. de la línea | PENDIENTE POR ENCARGO (MTO) | «Automático: producto MTO» |

- **El mes:** el del cumplido de la orden de compra y el del cumplido del pedido de venta.
- **Se recalculan:** cada corrida vuelve a calcular el motivo automático de las líneas pendientes
  cumplidas desde el inicio del mes de la ventana del job (y de los meses de historia que copie).
  Si cambia la regla que aplica, cambia el motivo; si ya no aplica ninguna, se quita.
- **Cuándo corren:** al final de `service-level-sync` y también al final de
  `supplier-service-level-sync`. Así un «AGOTADO» del proveedor llega el mismo día, corra primero
  el job que corra.
- **No reemplazan:** un motivo puesto por una persona (a mano o con el libro del área) nunca se
  toca. Si alguien quita un motivo automático, la siguiente corrida lo vuelve a poner.
- **El libro del área sí reemplaza un automático**, aunque la carga no marque `overwrite`: lo que
  dice una persona prima sobre la regla.
- **Un motivo desactivado o renombrado** en el catálogo no aplica: se pasa a la regla siguiente.
  Las reglas buscan los motivos por su código, y renombrar cambia el código.
- Hasta que exista la primera clasificación MTS/MTO, ningún producto cuenta como MTO.
- El detalle del job trae `automatic` (líneas que tomaron cada motivo, por código, y `removed`),
  `promotional` y `supply_types` (conteo MTS/MTO cuando se recalcula).
- La línea sigue contando en los KPIs como cualquier otra pendiente; solo deja de estar «sin
  motivo».

## Endpoints (`/api/v1/service-level`)

### Filtros

Todos los endpoints de lectura toman los mismos filtros.

| Parámetro | Qué filtra |
| --- | --- |
| `since`, `until` | Fecha del cumplido. Por defecto el mes actual; máximo `SERVICE_LEVEL_MAX_RANGE_DAYS`. |
| `co`, `warehouse`, `supplier` | Código del C.O., de la bodega o del proveedor comercial. |
| `seller` | `vendedor_key` (de `/options`). |
| `customer` | NIT. |
| `sku` | Una referencia exacta (el clic sobre un producto o un motivo × ítem). |
| `q` | Referencia, descripción o documento. |
| `reason` | Id del motivo, o `none` para las líneas sin motivo. |
| `responsible` | Responsable del motivo. |
| `product_class`, `customer_class` | `A`, `B`, `C` o `D`. |
| `pending` | `true`: solo las líneas con pendiente. `false`: solo las servidas. |
| `supply_type` | `MTS` o `MTO` del producto en su C.O. (2026-12-18). |

### Lista

| Método y ruta | Clave | Qué hace |
| --- | --- | --- |
| `GET /permissions` | abierta | Qué puede hacer el usuario en cada vista. |
| `GET /options` | cualquiera | C.O., bodegas, proveedores y vendedores del periodo, más los responsables. |
| `GET /lines` | `pendientes-pedidos` | Detalle de líneas con los KPIs de todo el filtro. |
| `POST /lines/export` | `pendientes-pedidos` | Pide el reporte en Excel de los filtros. Responde 202 y lo genera en segundo plano. |
| `GET /lines/exports`, `GET /lines/exports/{id}` | `pendientes-pedidos` | Los reportes del usuario (los últimos 20, guardados 7 días) y el estado de cada uno. |
| `GET /lines/exports/{id}/file` | `pendientes-pedidos` | Descarga un reporte terminado; 404 mientras se genera. |
| `PUT /lines/{line_key}/reason` | manage | Asigna o quita el motivo de una línea. Cuerpo `{reason_id \| null, note}`. |
| `PUT /lines/reason` | manage | Asignación en bloque. Cuerpo `{line_keys[≤500], reason_id, note}`. |
| `GET /dashboard` | cualquiera | KPIs, KPIs por C.O., serie diaria, pendiente por responsable y última ABCD. |
| `GET /dashboard/breakdown` | cualquiera | Desglose por la dimensión `dimension`. |
| `GET /pareto` | cualquiera | Curva de Pareto y ítems por clase del filtro: `kind=producto\|cliente` y los filtros comunes. |
| `POST /reasons/upload` | manage | Carga el libro del área (multipart `file`; `apply`, `overwrite`). Responde 202 y corre en segundo plano. |
| `GET /reasons/uploads`, `GET /reasons/uploads/{id}` | `pendientes-pedidos` | Las últimas cargas y el reporte de cada una. |
| `GET /classes` | cualquiera | Ventana de la próxima ABCD, cortes y último cálculo. |
| `POST /classes/recompute` | manage | Recalcula la ABCD ahora. |
| `GET /reasons` | cualquiera | Catálogo de motivos (`include_inactive`). |
| `GET /reasons/responsibles` | cualquiera | Responsables de los motivos activos. |
| `POST /reasons`, `PATCH /reasons/{id}` | manage | Crea, renombra, cambia el responsable o desactiva un motivo. Los motivos no se borran. |

### Detalle

**`GET /lines`**
- Paginación y orden: `sort` (`date`, `document`, `co`, `sku`, `supplier`, `customer`,
  `seller`, `qty_pending`, `value_pending` o `value`), `order`, `page` y `size` (hasta 200).
- Cada línea trae:
  - C.O., fecha del pedido y `updated_at` (la última modificación en SIESA);
  - documento, bodega, proveedor, referencia y descripción;
  - cantidades pedida, remisionada y pendiente, subtotal y valor pendiente;
  - NIT, razón social y vendedor;
  - clase del cliente y de la referencia;
  - motivo con su responsable y la nota;
  - `supply_type` (`MTS` o `MTO` del producto en su C.O.) y `reason_automatic` (`true` si el
    motivo lo puso una regla; se recalcula cada día). Ambos desde el 2026-12-18.
- Respuesta: `{items, total, page, size, since, until, kpis, bands, as_of}`. `as_of` es la última
  copia del job.

**Reporte en Excel (`POST /lines/export`, 2026-12-02)**
- Toma los filtros comunes y genera `Nivel de servicio dd-mm-aaaa a dd-mm-aaaa.xlsx` con dos hojas:
  - «Resumen»: el periodo, los cinco KPIs (total, con pendiente y nivel de servicio) y los KPIs
    por C.O.;
  - «Detalle»: cada línea del filtro (con `pending=true`, solo las pendientes), en el orden del
    libro del área. Las columnas son C.O., fechas del pedido, del cumplido y de actualización,
    documento, bodega, proveedor, referencia y descripción, cantidades pedida, remisionada y
    pendiente, subtotal y valor pendiente, NIT, razón social, sucursal, vendedor, motivo,
    responsable, observación, clases ABCD del producto y del cliente y «MTS/MTO».
- **Va en segundo plano:** un mes completo son unas 190.000 líneas y escribirlo toma más de un
  minuto, más de lo que espera una petición.
  - La respuesta es 202 con `{id, status: procesando, since, until, filters, …}`.
  - La pantalla consulta `GET /lines/exports/{id}` hasta `terminado` (`lines`, `size_bytes`) o
    `fallido` (`error`), y descarga `…/file`.
- **Dónde y cuánto tiempo:** el archivo queda en el bucket (`service-level/reports/<id>.xlsx`)
  7 días. Cada pedido de reporte borra los vencidos.
- **Quién:** cada persona ve y descarga solo sus reportes; un administrador, los de todos.
- **Tope:** 400.000 líneas. Si el filtro trae más, termina `fallido` y pide acotar el periodo o
  los filtros.
- Si un reinicio lo interrumpe, a los 30 minutos se muestra fallido.

**Asignar motivos**
- Solo las líneas con pendiente llevan motivo. Una línea servida responde 422.
- Un motivo inactivo no se puede asignar.

**`GET /dashboard`**
- Responde `kpis`, `by_co[{co, name, kpis}]`, `daily[{day, kpis}]` (la línea del NS día a día),
  `by_responsible` (la dona del valor pendiente), `as_of` y `classes`.

**`GET /dashboard/breakdown`**
- `dimension` puede ser `co`, `warehouse`, `supplier`, `seller`, `customer`, `responsible`,
  `reason`, `product`, `reason_item`, `product_class` o `customer_class`.
  - `responsible`, `reason`, `product` y `reason_item` solo toman líneas con pendiente.
  - `reason_item` trae el producto en `detail_key` y `detail_name`.
- Cada fila trae valor solicitado, facturado y pendiente, `ns_value`, `pending_pct`, cantidades,
  líneas y pedidos.
- Orden: `sort` (`value`, `value_pending`, `qty_pending`, `ns_value`, `name` o `key`), con
  paginación.

**`GET /pareto`**
- Sigue **todos los filtros** (periodo, C.O., proveedor, cliente, clase, motivo …): suma el valor
  solicitado de las líneas del filtro por ítem (cada producto en su C.O., o cada NIT).
- `points`: unos 100 puntos `{items, value}`, % de ítems contra % del valor, de (0, 0) a (1, 1).
- `classes`: siempre A, B, C y D con `items`, `value` y `share` (parte del valor del filtro). La
  clase de cada ítem es la del último cálculo; D si no la tiene.
- `run`: el último cálculo de la ABCD.

**Carga del libro del área (`POST /reasons/upload`)**

Lleva a la plataforma los motivos que el área asignaba en su libro mensual («PEDIDOS 10-2026.xlsx»,
hoja «Nivel de servicio»), para no perder el histórico.

- **Columnas** (por nombre de encabezado, en cualquier orden): `Nro documento`, `Referencia` y
  `MOTIVO` son obligatorias; `C.O.` y `Fecha` se usan si están. `RESPONSABLE` se ignora: el
  responsable lo dice el catálogo.
- **Cruce:** C.O. + documento + referencia. SIESA repite números de documento entre C.O.
  (`PVR-5420` está en 003 y en 001). El libro trae el número con ceros (`PV-00037152`) y el DWH sin
  ellos (`PV-37152`); se normaliza.
- Solo cuentan las filas con motivo. El motivo se busca por nombre en el catálogo (sin tildes, sin
  importar mayúsculas ni espacios).
- **Qué hace con cada fila:**
  - la línea pendiente toma el motivo (`assigned`), o ya lo tenía (`unchanged`);
  - si tiene otro motivo lo conserva (`kept`), salvo con `overwrite=true`;
  - no se aplica si la línea no está en la plataforma (`not_found`; `months_not_copied` dice qué
    meses le faltan al job), si en el DWH no tiene pendiente (`not_pending`), si el motivo no está
    en el catálogo (`unknown_reason`), si la misma línea trae dos motivos (`conflicts`) o si el
    documento o la referencia no sirven (`invalid`).
- `months` da, por mes, las filas con motivo y cuántas cruzaron. `issues` lista hasta 300 filas
  con su problema (`issues_total` las cuenta todas).
- **Segundo plano:** leer un mes de libro (~190.000 filas, 22 MB) toma cerca de un minuto, así
  que la carga responde 202 con `status = procesando`; la pantalla consulta
  `GET /reasons/uploads/{id}` hasta `terminada` (con `report`) o `fallida` (con `error`). Sin
  `apply=true` es una simulación que no escribe nada. Una carga que un reinicio interrumpió se
  muestra fallida a los 30 minutos.
- Tope: `SERVICE_LEVEL_MAX_UPLOAD_MB` (60).

## Puntos por confirmar con el área

- **Conteo de pedidos.** El DWH tiene 30.984 pedidos cumplidos al 24 de noviembre y el tablero
  32.496. Las líneas y el valor cuadran a menos de 0,1 %. No se sabe qué cuenta el tablero
  (¿pedidos sin líneas?).
- **Bandas de color.** Se dedujeron de las capturas y se pueden configurar.
- **Pendiente frente a lo remisionado.** El pendiente se mide contra lo remisionado (lo facturado
  nunca lo supera). `cant_facturada` existe en la vista por si el área lo pide contra factura.
- **Obsequios.** Las líneas de obsequio (`es_obsequio` en la vista) entran en líneas y cantidad,
  pero tienen valor 0.
