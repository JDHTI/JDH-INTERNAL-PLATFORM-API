# ODC pendientes y Compras ingresadas

Dos vistas de la sección **«Ventas e inventarios»** (2026-12-07). Las dos se leen en vivo del DWH y son de solo lectura.

- **ODC pendientes:** lo que falta por llegar de las órdenes de compra.
- **Compras ingresadas:** lo que entró al almacén menos lo que se devolvió a los proveedores.

La API está en `app/modules/purchases`, bajo `/api/v1/purchases`.

## Permisos

| Clave | Áreas por defecto | `read` | `manage` |
| --- | --- | --- | --- |
| `odc-pendientes` | BI y Abastecimiento | `/purchases/pending/*` | — |
| `compras-ingresadas` | BI y Abastecimiento | `/purchases/received/*` | — |

Cualquiera de las dos claves abre también:
- las opciones de los filtros (`GET /inventory/options`, compartidas con Inventarios);
- el buscador de proveedores (`GET /commercial/suppliers`).

## Reglas comunes

- **C.O.:** el del documento (`co_docto`).
- **Proveedor:** el proveedor comercial de la referencia (`consumo.productos.cod_proveedor`). Es el mismo que las vistas del DWH escriben como «cód - nombre»: coincide en el 100 % de las líneas. Los filtros de producto y de proveedor son los mismos de Inventarios.
- **NIT:** el proveedor legal de la orden o del documento, sin dígito de verificación.
- **Valores:** antes de IVA.
- **Canal:** no aplica, porque las compras no tienen cliente.

## ODC pendientes

**Fuente:** `consumo.ordenes_compra_pendientes`, las líneas de órdenes de compra aprobadas o parciales con cantidad por llegar.
- Incluye ODC y OCI, sin solicitudes.
- El 2026-12-07 eran 5.355 líneas de 1.236 órdenes, leídas completas en 0,8 s y guardadas 10 minutos. La API las agrupa en memoria.

**Valor pendiente** = (`valor_neto` − `valor_impuestos`) × pendiente ÷ ordenada. Es el valor de la línea después de descuentos y antes de IVA. Difiere del bruto en 28 líneas. Se entrega también el valor con IVA (`valor_neto_pendiente`).

**Período** (2026-12-23): `year` y `month` filtran las órdenes por su fecha (`fecha_orden`), por ejemplo los pendientes de órdenes de 2025. Sin ellos entran todas las órdenes; la pantalla manda el año en curso por defecto.

**Antigüedad:** días desde la orden, en cuatro tramos: 0–15, 16–30, 31–60 y más de 60. Cada tramo trae valor, líneas y participación.

**Lead time pactado:**
- Son los días de entrega del NIT de la orden en su C.O., tomados de la tabla que carga Nivel de servicio de proveedores (`supplier_sl_lead_times`).
- El de un grupo es el promedio ponderado por el valor pendiente de sus líneas que tienen días.
- Una línea sin días pactados no cuenta.

**Lead time real:**
- Son los días entre la orden y la entrada de almacén (EA) de las entradas de los últimos 90 días, promediados por línea, en el mismo grupo.
- Por orden no aplica.

**Desglose** (`by`): `proveedor` (por defecto), `nit`, `co`, `bodega`, `categoria`, `subcategoria`, `linea`, `fabricante` u `orden`. Las filas van de mayor a menor valor pendiente. Cada fila trae:
- el valor pendiente con y sin IVA;
- las órdenes y las líneas;
- el valor de más de 30 días;
- la orden más antigua y sus días;
- el lead time pactado y el real.

**Búsqueda** (`q`): busca en la orden, la referencia, la descripción, el proveedor, el NIT y la razón social.

**Validación** (2026-12-07): $11.150 M pendientes en 1.236 órdenes.

| Tramo | Valor | Participación |
| --- | --- | --- |
| 0–15 días | $10.361 M | 92,9 % |
| 16–30 días | $363 M | 3,3 % |
| 31–60 días | $254 M | 2,3 % |
| Más de 60 días | $171 M | 1,5 % |

- Lead time pactado general: 9,1 días. Real: 5,9 días.
- Team Foods: pactado 4,3 días, real 2,2 días.
- Las OCI son 129 líneas por $6 M, pero de hasta 868 días (OCI-43, de 2024).

## Compras ingresadas

**Fuente:** `consumo.entradas_compras`, con `valor_subtotal_local` (antes de IVA) y sin anuladas.

**Origen** de cada línea (2026-12-23, validado con dwh-agent):

| Origen | Documentos | 2026 (al 2026-12-23) | ¿Suma al total? |
| --- | --- | --- | --- |
| `nacional` | entradas de almacén (`EA-`) menos devoluciones a proveedores (`DE-`, negativas) | $285.343 M | sí |
| `importacion` | mercancía importada: entradas automáticas de importación (`EAI-`) sobre una referencia | $3.559 M | sí |
| `gastos_importacion` | las demás facturas de la importación (`EAI-` sobre referencias `SERVICIO…`): fletes, puerto, aduana e impuestos | $2.763 M | no, va aparte |
| `sobrecostos` | ajustes de valor de compras (`SBC-`, cantidad 0) | $837 M | no, va aparte |

- **Total de «compras»** = nacional + mercancía importada (decisión del área, 2026-12-23): $288.902 M en 2026. Antes la vista contaba solo `EA` y `DE` y dejaba fuera las importaciones.
- Gran parte de los gastos de importación son impuestos: $1.328 M de impuesto al consumo de licores y $432 M de «IMPUESTO DE IMPORTACION» 19 % y 5 %.
- No entran `EDI-` (la cantidad física de la importación, en $0) ni los traslados.
- Noviembre 2026 no tuvo importaciones: si el área ve un descuadre en ese mes, no viene de ahí.
- Cada línea trae su **motivo** de SIESA (`desc_motivo`): ENTRADA POR COMPRAS, ENTRADAS POR IMPORTACIONES, GASTOS DE IMPORTACION 5 %, MERCANCIA AVERIADA…
- **Período:** un año completo (`year`) o un mes de ese año (`month`), como los eligen las dos listas de la pantalla (2026-12-23). Por defecto, el año en curso hasta hoy; un mes sin año es del año en curso.
- `since` y `until` (días `AAAA-MM-DD` o meses `AAAA-MM`, hasta 24 meses) siguen funcionando para quien los mande, pero `year` y `month` ganan y la pantalla ya no los usa.

**Desglose** (`by`): `mes` (por defecto), `proveedor`, `nit`, `co`, `bodega`, `categoria`, `subcategoria`, `linea`, `fabricante`, `origen` o `motivo`.
- Meses, C.O. y bodegas van en orden; los orígenes, en el orden de la tabla de arriba; los motivos, de mayor a menor valor (neto más gastos y sobrecostos); el resto, de mayor a menor neto.
- Cada fila y el total traen:
  - entradas (EA y mercancía importada), devoluciones (positivas) y neto;
  - la mercancía importada (`imports`, dentro del neto), los gastos de importación (`import_costs`) y los sobrecostos (`surcharges`), estos dos fuera del neto;
  - documentos (EA y EAI de mercancía) y órdenes de compra (de las EA);
  - referencias y proveedores del neto;
  - lead time real (orden → entrada), de las entradas nacionales.
- `data_until` es el último día con entradas en el DWH.

**Validación** (2026, al 2026-12-07):
- Entradas $266.798 M, devoluciones $3.204 M y neto $263.594 M.
- 34.991 documentos y 31.996 órdenes.
- Lead time real: 6,6 días.
- Noviembre: entradas $27.387 M y devoluciones $502 M. El año por mes se lee en 1 a 6 s.

## Endpoints (`/api/v1/purchases`)

Filtros comunes:

| Filtro | Qué es |
| --- | --- |
| `co` | C.O. |
| `category`, `subcategory`, `line`, `manufacturer` | valores del producto |
| `supplier` | código del proveedor comercial |
| `nit` | NIT del proveedor legal |
| `warehouse` | una bodega, por código; abre las líneas de una fila «por bodega» |
| `document` | una orden de compra exacta (`ODC-64102`); abre las líneas de una fila «por orden». En compras ingresadas filtra la orden de la entrada (`docto_orden`) |
| `q` | búsqueda; solo aplica a pendientes |
| `year`, `month` | el año (2000 en adelante) y el mes (1 a 12). En pendientes, por fecha de la orden; en compras ingresadas, el período leído |
| `origin` | solo compras ingresadas: `nacional`, `importacion`, `gastos_importacion` o `sobrecostos` |
| `reason` | solo compras ingresadas: un motivo exacto de SIESA (`desc_motivo`) |
| C.O. «Nacional» | la pantalla lo ofrece en el filtro de C.O.: equivale a no mandar `co` |

| Método y ruta | Qué devuelve |
| --- | --- |
| `GET /pending/summary?by=` | Tramos de antigüedad, filas del desglose y total, con `read_at` (la hora de la foto) |
| `GET /pending/lines` | Líneas pendientes por página. Admite `bucket` (`0-15`, `16-30`, `31-60` o `61+`), `sort` (`value`, `days`, `order_date`, `document`, `co`, `supplier` o `sku`), `order`, `page` y `size` (≤ 200) |
| `GET /pending/export` | CSV con todas las líneas del filtro, la más antigua primero |
| `GET /received/summary?by=&since=&until=` | Filas del desglose y total |
| `GET /received/export` | CSV con las filas del desglose y el total al final |

Los CSV van separados por `;`, con coma decimal y en UTF-8 con BOM, para que Excel en español los abra tal cual.

## Lectura

- Se usa la misma conexión de solo lectura y la misma configuración que Inventarios: `INVENTORY_DWH_TIMEOUT_SECONDS` (25 s) e `INVENTORY_CACHE_SECONDS` (600 s).
- Compras ingresadas guarda sus respuestas `PURCHASES_ENTRIES_CACHE_SECONDS` (3 600 s): las entradas solo cambian con la carga de la mañana del DWH.
- Corren a lo sumo dos consultas a la vez.
- Las consultas van marcadas `/* plataforma:compras */`.
- Si el DWH no responde, la API devuelve 503.

### ODC pendientes y el corte de 30 s del proxy

- Las líneas pendientes, los días pactados y las entradas recientes (lead time real) se leen a la vez, con un límite común de 25 s. Antes se leían una tras otra: el 2026-12-23, a las 09:10, el resumen tardó 34,5 s y el proxy lo cortó.
- Si el DWH tarda más, la API responde 503 con «intenta de nuevo en un momento». Las lecturas siguen y dejan la respuesta en caché para el reintento.

### Compras ingresadas y el corte de 30 s del proxy

- El desglose y su total salen de una sola lectura (`grouping sets`). El año en curso por proveedor tarda unos 2,5 s en el DWH (2026-12-21).
- Esa lectura, los nombres de C.O. o bodegas y el último día con entradas corren a la vez. El último día se busca primero en los 120 días recientes, por el índice de fecha.
- La respuesta completa tiene un límite de `INVENTORY_DWH_TIMEOUT_SECONDS` (25 s). Si el DWH tarda más, la API responde 503 con «intenta de nuevo en un momento», antes de que el proxy corte la petición a los 30 s.
- La lectura no se cancela con la petición: sigue hasta terminar y deja la respuesta en caché, así que el reintento suele salir de inmediato. Dos peticiones iguales al mismo tiempo comparten una sola lectura.
