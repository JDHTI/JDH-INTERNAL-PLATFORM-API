# Nivel de servicio de proveedores (Abastecimiento)

Reemplaza el aplicativo propio del área (2026-12-03). Mide si los proveedores entregan las
órdenes de compra a tiempo y completas, y guarda por qué no.

Rutas bajo `/api/v1/supplier-service-level`. Hay tres vistas, cada una con su clave del catálogo
(área por defecto `abastecimiento`):

| Clave | Vista | `read` | `manage` |
| --- | --- | --- | --- |
| `nivel-servicio-proveedores` | Nivel de servicio (por ítem) | líneas, KPIs, motivos, opciones, novedades, tablero y tiempos de entrega | motivos de incumplimiento y de faltante, observaciones, corrección de la orden original, catálogo de motivos, tiempos de entrega |
| `novedades-entrega-proveedores` | Novedades por incumplimiento de entrega (por orden) | órdenes con líneas incumplidas, sus líneas y el tablero | motivo de incumplimiento a todas las líneas incumplidas de una o varias órdenes |
| `tablero-proveedores` | Tablero de proveedores (2026-12-04) | tablero, opciones y motivos; no ve líneas ni órdenes | — |

`GET /permissions` es abierto y responde `can_manage` (gestiona la vista por ítem) y
`can_manage_novelties` (asigna motivos por orden).

## De dónde salen los datos

- **Líneas:** `consumo.ordenes_compra_lineas` (DWH PR #174). Son las órdenes «ODC» con fecha de
  cumplido y la línea en estado 3; se excluyen las líneas que SIESA borró. Es la regla del
  archivo «base» del área: 820 de 820 líneas el 2026-12-01.
- **Entradas:** `consumo.entradas_compras` (EA, ENTRADA POR COMPRAS, sin anuladas). Se cruzan por
  C.O., orden, referencia y bodega. Con el archivo «base» del 2026-12-01, 732 de 820 líneas tienen
  entrada; las 88 sin entrada son las que tienen cantidad de entrada 0.
- **Encabezados de órdenes:** para encontrar la orden original de una referencia.
- **Job `supplier-service-level-sync`:**
  - corre lunes a sábado, después de la secuencia `abastecimiento`;
  - relee 45 días por fecha de cumplido y los encabezados de 200 días;
  - copia meses completos de historia desde 2024-01, 6 por corrida.
- **Job `supplier-orders-history`:** los domingos a las 06:00 copia todos los encabezados.
- Mientras la vista no exista, el job no hace nada y lo dice en su detalle.

## Reglas

1. **Periodo:** día de cumplido de la orden (hora de Bogotá). Por defecto, el mes en curso.
2. **Fecha entrega real:** la primera y la última entrada de la línea.
   - **A tiempo** se mide con la **primera** entrada, aunque traiga solo una parte (OTIF: «llega a
     tiempo parcial», 2026-12-04).
   - **Completa** («in full») es que no quede cantidad pendiente.
3. **Fecha orden original:** cuando el proveedor entrega por partes, el resto va en otra orden
   cuyo «Docto. referencia» es la orden original. Hay cuatro casos (`date_source`):

   | Caso | Cuándo | Fecha que cuenta |
   | --- | --- | --- |
   | `automatica` | la referencia es una orden del mismo proveedor (NIT), distinta y no posterior | la de esa orden; se sigue la cadena hasta 5 saltos |
   | `por_revisar` | la referencia parece un número de orden y no es una orden del proveedor | la de la propia orden, hasta que alguien la corrija |
   | `manual` | alguien escribió la orden original (`PUT /orders/original`), validada con la misma regla | la de esa orden, para todas las líneas de la orden |
   | `pedido` | no hay referencia, o es un texto que no es una orden (`FE190`, `ASIGNACION`) | la de la propia orden |

4. **Fecha límite:** la fecha que cuenta + los días de entrega del proveedor en el C.O.
   (tabla de tiempos de entrega por C.O. + NIT).
   - Se cuentan **días hábiles de lunes a sábado**: se salta el domingo; los festivos todavía no.
   - Con `SUPPLIER_SERVICE_LEVEL_BUSINESS_DAYS=false` se cuentan días calendario.
5. **Estado de la línea (`status`):**

   | Estado | Cuándo |
   | --- | --- |
   | `cumplida` | la primera entrada llegó hasta la fecha límite |
   | `incumplida` | llegó después; `days_late` dice cuántos días |
   | `sin_entrada` | no llegó nada |
   | `sin_tiempo` | el proveedor no tiene días de entrega en ese C.O. |

6. **Motivos.** Hay dos catálogos, sembrados de «MOTIVOS NS PROVEEDORES.xlsx», cada motivo con
   su responsable (PROVEEDOR, JDH, COMPRAS, EXTERNO):
   - `incumplimiento`: solo para líneas `incumplida`;
   - `faltante`: solo para líneas con cantidad pendiente.

7. **«AGOTADO» automático (2026-12-18).** Una línea con **cantidad de entrada > 0** y
   **cantidad pendiente > 0** toma sola el motivo de faltante «AGOTADO».
   - Lo pone el job `supplier-service-level-sync` en cada corrida, sobre toda la copia.
     `shortage_by` es «Automático: entrada con pendiente».
   - Se recalcula: si la línea deja de cumplir la regla (llegó el resto), el motivo automático
     se quita.
   - Nunca reemplaza un motivo de faltante puesto a mano. Si alguien lo cambia o lo quita a mano,
     queda como de una persona y el job no lo vuelve a tocar.
   - Una línea sin ninguna entrada (`sin_entrada`) no lo toma.
   - Desactivar «AGOTADO» en el catálogo apaga la regla (los ya puestos se quedan).
   - Nivel de servicio (pedidos de venta) lee estos motivos por producto + C.O. + mes; ver
     `docs/nivel-servicio.md`.

### KPIs (`kpis` de `GET /lines` y `GET /orders`)

| Tarjeta | Campos |
| --- | --- |
| **Líneas** | `lines` (totales), `on_time` (cumplidas), `late` (incumplidas); `lines_ratio` = `on_time / lines`. También `no_entry` y `no_lead_time` |
| **Valor** | `value` (total: precio × cantidad ordenada), `value_pending` (precio × cantidad pendiente); `value_ratio` = 1 − pendiente / total |
| **Fechas de orden** | `dates_automatic` (corregidas automáticamente), `dates_to_review` (por revisar), `dates_manual` |
| **Contadores** | `lines_pending`, `late_without_reason`, `pending_without_reason` (faltantes sin motivo) |

Las fracciones van de 0 a 1 y son `null` cuando no hay líneas o valor.

### Comprobado con el archivo del 2026-12-01

De las 695 líneas con entrada y tiempo de entrega, llegaron a tiempo por su primera entrada:
- **82 %** contando días hábiles (572);
- **71 %** contando días calendario (496).

El tablero del área mostraba 78 % en su captura. **Por confirmar con el área:**
- días hábiles o calendario, y si se descuentan festivos;
- qué hacer con los proveedores sin tiempo de entrega;
- si las «OCI» (importaciones) entran.

## Tablero (`tablero-proveedores`, 2026-12-04)

Como el tablero de Nivel de servicio interno: tarjetas, tablas que filtran en jerarquía y
barras de OTIF por C.O.

### Tarjetas (`GET /dashboard` → `kpis`)

| Tarjeta | Campos | Indicador |
| --- | --- | --- |
| **Cantidades** | `qty` (solicitada), `qty_pending`, `qty_received` (entregada) | `qty_ratio` = entregada / solicitada |
| **Órdenes de compra** | `orders` (emitidas), `in_full` (sin pendientes), `otif` (completas) | `in_full_ratio` = sin pendientes / emitidas |
| **Tiempo de entrega** | `admitted` (órdenes admitidas), `on_time` (entregadas a tiempo), `late` (incumplidas) | `on_time_ratio` = a tiempo / admitidas |
| **OTIF** | `on_time_ratio`, `in_full_ratio`, `value`, `value_pending` | `otif_ratio` = on time × in full |
| **Valor** | `value` (solicitado), `value_pending`, `value_received` (entregado) | `value_ratio` = entregado / solicitado |
| **Líneas** | `lines` (solicitadas), `lines_pending` (con pendiente), `lines_received` (entregadas) | `lines_ratio` = entregadas / solicitadas |

Por orden:
- **admitida:** el proveedor tiene días de entrega en el C.O.;
- **a tiempo:** admitida y su primera entrada llegó hasta la fecha límite (una orden sin entradas
  no está a tiempo);
- **sin pendientes (in full):** ninguna línea queda con pendiente;
- **completa (OTIF):** a tiempo y sin pendientes.

Se suman también `lines_on_time`, `lines_late`, `items` (referencias) y `suppliers`.

`by_co` trae las mismas sumas por C.O.: el detalle por C.O. y las barras horizontales del OTIF
(`on_time_ratio`, `in_full_ratio` y `otif_ratio` de cada una).

### Tablas (`GET /dashboard/breakdown?dimension=…`)

Mismos filtros que las líneas, más `sort` (`value`, `value_pending`, `lines`, `orders`,
`on_time`, `in_full`, `otif`, `name`, `key`), `order`, `page` y `size`. Cada fila trae `key`,
`name`, `detail_key` y `detail_name` (en los pares), `label`, `supplier_class`, `item_class`,
`responsible` (en motivos) y `totals` con las mismas sumas y fracciones de las tarjetas.

La respuesta trae `filters`: los filtros que pone un clic en la fila (`key` → el primero,
`detail_key` → el segundo). Así se arma la jerarquía:

| Tabla | `dimension` | Clic filtra |
| --- | --- | --- |
| Valor por proveedor | `supplier` | `supplier` |
| Descripción ítem por ABCD | `item` (con `item_class`) | `sku` |
| Proveedor × ítem | `supplier_item` | `supplier` + `sku` |
| C.O. × proveedor | `co_supplier` | `co` + `supplier` |
| Clasificación general de proveedores ABCD | `supplier_class` (`totals.suppliers` es el recuento) | `supplier_class` |
| Recuento general de referencias por ABCD | `item_class` (`totals.items` es el recuento) | `item_class` |
| Clasificación por proveedor ABCD desglosado | `supplier_item_class` (proveedor × clase de sus referencias) | `supplier` + `item_class` |
| Motivos por incumplimiento | `delay_reason` (solo líneas incumplidas; sin motivo es `key` null) | `delay_reason` (`none` si es null) |
| Motivos faltantes | `shortage_reason` (solo líneas con pendiente) | `shortage_reason` (`none` si es null) |
| Detalle por C.O. | `co` | `co` |

**ABCD:**
- Proveedores (NIT) y referencias se ordenan por el valor solicitado **del periodo**.
- Cortes: A hasta 80 % acumulado, B hasta 95 %, C hasta 99 % y D el resto
  (`SUPPLIER_SERVICE_LEVEL_ABCD_CUTS`).
- La clasificación usa solo el periodo, no los demás filtros: filtrar por una clase no cambia la
  clase de nadie.

**Limpiar filtros:** limpia todo menos el periodo (comportamiento de la UI).

## Endpoints

### Filtros de líneas

| Parámetro | Uso |
| --- | --- |
| `since`, `until` | días de cumplido |
| `co` | `001` |
| `supplier` | NIT del proveedor de la orden |
| `document` | una orden exacta; acepta `ODC-00035123` o `35123` |
| `q` | referencia, descripción, orden o referencia de la orden |
| `status` | `cumplida`, `incumplida`, `sin_entrada` o `sin_tiempo` |
| `delay_reason`, `shortage_reason` | id del motivo, o `none` para las líneas que aplican y no tienen motivo |
| `pending` | `true`: solo líneas con cantidad pendiente |
| `dates_to_review` | `true`: solo las fechas por revisar |
| `sku` | una referencia exacta |
| `supplier_class`, `item_class` | clase ABCD (A–D) del proveedor o de la referencia en el periodo |
| `delay_responsible`, `shortage_responsible` | responsable del motivo de las líneas incumplidas o con pendiente |

«Faltantes sin motivo» es `shortage_reason=none`.

### Vista por ítem (Nivel de servicio)

- `GET /lines`: filtros, `sort`, `order`, `page` y `size` (hasta 200).
  - `sort` acepta `fulfilled`, `order_date`, `effective_date`, `entry_date`, `document`, `co`,
    `supplier`, `sku`, `reference`, `qty_pending`, `value_pending`, `value` y `days_late` (el
    orden por defecto).
  - Responde `items`, `total`, `kpis` y `as_of`.
- **Columnas de la pantalla:**

  | Columna | Campo |
  | --- | --- |
  | C.O. | `co` |
  | Nro orden | `document` |
  | Proveedor | `supplier_label` (o `supplier_name` y `supplier_nit`) |
  | Referencia | `sku` |
  | Desc. item | `description` |
  | Fecha orden | `order_date` |
  | Fecha orden original | `effective_date`, con `date_source` y `original_document` |
  | Fecha entrega real | `first_entry_on` – `last_entry_on`, con las EA en `entry_documents` |
  | Cant. ordenada / entrada inv. / pendiente | `qty_ordered` / `qty_received` / `qty_pending` |
  | Docto. referencia | `reference` |
  | Valor pendiente | `value_pending` |
  | Observaciones | `note` |
  | Cumplimiento | `status`, con `deadline`, `lead_days`, `delivery_type` y `days_late` |
  | Motivo (incumplimiento) | `delay_reason` |
  | Motivo (faltante) | `shortage_reason` |
  | Corregir manualmente | `PUT /orders/original` |

- `PUT /lines/reason`: `{kind: "incumplimiento" | "faltante", line_keys: [≤500], reason_id | null}`.
- `PUT /lines/{line_key}/note`: `{note}`. Vacío la borra.
- `PUT /orders/original`: `{co, document, original: "ODC-35000" | "35000" | null, original_co?}`.
  - Valida que la orden original sea del mismo proveedor, distinta y no posterior.
  - Aplica a toda la orden y responde con sus líneas.
  - `null` vuelve a la regla automática.
  - Errores: 404 si la orden no está en la plataforma; 422 si la original no existe, es de otro
    proveedor o es posterior.

### Vista por orden (Novedades por incumplimiento de entrega)

- `GET /orders`: parámetros `since`, `until`, `co`, `supplier` (NIT), `document` (parte del
  número), `without_reason` («Trabajar solo lo que no tiene motivo»), `sort`, `order`, `page` y
  `size`.
  - `sort` acepta `late_lines`, `late_value`, `value`, `order_date`, `entry_date`, `document`,
    `co` y `supplier`.
  - Cada fila es C.O. + orden con sus líneas incumplidas:

    | Columna | Campo |
    | --- | --- |
    | Proveedor | `supplier_label` o `supplier_name` |
    | Líneas incumplidas | `late_lines` |
    | Valor | `late_value` de las incumplidas; `value` de toda la orden |
    | Fecha de la orden | `effective_date`, la que cuenta |
    | Fecha entrega real | `first_entry_on` – `last_entry_on` |
    | Motivo asignado | `reason` si todas las incumplidas tienen el mismo; `mixed_reasons` si difieren |
    | Pendientes de motivo | `late_without_reason` |

  - Los `kpis` de la respuesta son los del periodo y los filtros: líneas incumplidas, sin motivo…
- `PUT /orders/reason`: `{orders: [{co, document}] (≤200), reason_id | null}`.
  - Asigna el motivo de incumplimiento a **todas las líneas incumplidas** de esas órdenes.
  - Responde `updated`, la cantidad de líneas.
- «Ver líneas»: `GET /lines?co=…&document=…`.

### Catálogo y tiempos de entrega

- **Motivos:**
  - `GET /reasons?kind=incumplimiento|faltante&include_inactive=`
  - `POST /reasons`: `{kind, name, responsible}`
  - `PATCH /reasons/{id}`: `{name?, responsible?, is_active?}`
  - `GET /reasons/responsibles`
- **Tiempos de entrega:**
  - `GET /lead-times?co=&q=&page=&size=`
  - `PUT /lead-times`: `{co, nit, supplier_name?, days?, delivery_type?}`. `delivery_type` es
    DIRECTA, INDIRECTA o TRASLADO.
  - `DELETE /lead-times/{co}/{nit}`
  - `POST /lead-times/upload?replace=false`: el libro «Tiempos de entrega Proveedor» con las
    columnas C.O., Proveedor, NIT, Tiempo entrega (días) y Tipo entrega.
    - El C.O. `1` se guarda como `001`.
    - Un C.O. + NIT repetido se queda con la última fila.
    - `replace=true` borra los que el libro no trae.
    - Responde `saved` y `problems`, las filas que no tomó.
- `GET /options`: los C.O. y proveedores del periodo, y los responsables.

## Después de desplegar

1. Desplegar el DWH #174 y correr una vez el comando de líneas borradas que indica ese PR.
2. Cargar los tiempos de entrega con `POST /lead-times/upload` y el libro del área.
3. Correr a mano `supplier-orders-history` y después `supplier-service-level-sync`, unas 6 veces
   para traer la historia desde 2024.
4. En `/ti/administracion/permisos`, dar a los roles del área `read` o `manage` sobre las tres
   claves (`tablero-proveedores` solo tiene `read`).
