# Costos (Abastecimiento)

Costos reemplaza el aplicativo externo «Control de Precios JDH». Ese aplicativo funcionaba
cargando en Excel las cotizaciones, las referencias, las entradas de compra, el inventario y los
proveedores. Esos datos ya están en el DWH (esquema `consumo`), así que la plataforma los lee
directamente. Solo queda interno lo que el DWH no tiene: el maestro de márgenes, los motivos,
las notas crédito y las alzas que envían los proveedores.

Es un grupo del área **Abastecimiento** con cinco vistas independientes, cada una con su
clave de permiso:

| Vista | Clave | `read` | `manage` |
| --- | --- | --- | --- |
| Análisis de entradas | `analisis-entradas` | ver las entradas y su estado | asignar el motivo de una línea |
| Novedades y notas crédito | `novedades-compras` | bandeja, historial, soporte | motivo, nota crédito, catálogo de motivos |
| Alzas de proveedor | `alzas-proveedor` | solicitudes y plantilla | cargar, crear, editar, aprobar, rechazar |
| Acumulado de alzas | `acumulado-alzas` | histórico y análisis (`/commercial/price-increases`), comunicado desde el análisis | fecha de SIESA, carga del libro, lotes de cargue (también desde el análisis) |
| Ajuste de criterios | `configuracion-costos` | el umbral de novedad y su historial | cambiar el umbral |

La migración `0081` crea el área con tres roles:
- «Líder de área»: `*`.
- «Analista de costos»: las cuatro primeras claves. `configuracion-costos` (2026-12-09) se le
  concede rol por rol desde el panel; el líder la tiene sin hacer nada.
- «Comprador»: `novedades-compras`. Equivale al rol COMPRADOR del aplicativo anterior, que
  solo veía y editaba las novedades.

`GET /costs/permissions` dice qué puede hacer la persona en cada vista. No exige permiso:
quien no tiene acceso recibe `false`, no un 403.

Código: `app/modules/costs/`. Tablas: migración `0081_costs_novelties`.

## Análisis de entradas

Cada línea es una entrada de compra de SIESA (`EA`, motivo «ENTRADA POR COMPRAS», precio
mayor que 0). Se compara con la **cotización del proveedor vigente el día de la entrada**.

- **Cotización vigente:** la última activación anterior o igual a la fecha de la entrada, para
  el mismo NIT, referencia y unidad de medida. Si hay varias, gana la de la misma sucursal del
  proveedor.
- **Por qué no la última cotización:** el aplicativo anterior comparaba con la última aunque se
  hubiera activado después de la entrada. Eso marcaba como «Revisar» líneas que estaban bien
  el día en que entraron.
  - Ejemplo: EA-60379 (sku 1001, 2026-05-07) entró a 49.384,67. La cotización vigente ese
    día, activada el 2026-02-02, era 49.384,67, así que la línea está bien.
  - El aplicativo la comparaba con la del 2026-07-01 (50.372,37) y la marcaba como
    diferencia.
- **Qué es cada precio:**
  - **Precio** (`unit_price`): el precio unitario de *esta* entrada, antes de impuestos, como
    lo recibió SIESA.
  - **Cotización** (`quotation`): lo que *debió* costar la entrada, o sea el precio unitario de
    la cotización vigente menos su Tasa 1. Contra ella se mide la novedad.
  - **Tasa 1** (`discount_pct`): el descuento por escala de la cotización, como fracción (0,2
    es 20 %). El DWH lo trae en puntos y a veces con signo (`20.0000`); la API lo divide por 100
    y toma el valor absoluto.
  - **Cotización lista** (`quotation_list_price`): el precio unitario de la cotización antes de
    la Tasa 1.
- **Por qué se resta la Tasa 1 (2026-11-24):** UN SOLO PROVEEDOR S.A. cotiza el sku 21119 a
  8.246 con Tasa 1 de 20 %, y la EA-205060 lo recibió a 6.596,80 (8.246 × 0,8). Sin restarla,
  esa línea correcta salía como novedad de −20 %. Con las entradas del 2026-05-04 al 2026-11-20,
  2.560 líneas tienen Tasa 1. Al restarla, las novedades bajan de 13.362 a 12.762.
- **Entradas a precio lleno:** algunas bodegas reciben sin la Tasa 1. Con UN SOLO PROVEEDOR
  pasa en BTA9, CTG1, BAQ1 y MDE4, y con parte de Nestlé (5 %) también. La cotización del DWH no
  distingue C.O. (`centro_operacion_id` vacío), así que esas líneas salen como novedad de +25 %
  o +5,26 %. El motivo que les corresponde es «DESCUENTO NO APLICADO».

**Estado de la línea**, con el umbral de novedad de «Ajuste de criterios» (±1 % desde el
2026-12-09; antes era el 0,1 % de `COSTS_NOVELTY_THRESHOLD`, que ya no se lee):

| Estado | Etiqueta | Cuándo |
| --- | --- | --- |
| `ok` | Correcta | \|precio / cotización − 1\| ≤ umbral (el borde cuenta como correcta) |
| `novedad` | Con novedad | por encima del umbral, suba o baje |
| `sin_cotizacion` | Sin cotización | el proveedor no tenía cotización para esa referencia y unidad ese día |

«Solo novedades» (`novelty=true`) muestra `novedad` y `sin_cotizacion`. La respuesta trae en
`threshold` el umbral con que se calcularon los estados.

Con las entradas del 2026-05-04 al 2026-11-20 (89.622 líneas), con la Tasa 1 restada y el
umbral de 0,1 %: 74.647 `ok`, 12.762 `novedad` y 2.213 `sin_cotizacion`. La consulta tarda
9,4 s para el semestre y unos 3 s para un mes.

## Ajuste de criterios (2026-12-09)

Como BI ajusta las reglas del cotizador en su «Ajuste de criterios» (clave `ajuste-costos`,
[ajuste-costos.md](ajuste-costos.md)), Abastecimiento ajusta aquí los criterios de Costos sin
desplegar. Clave `configuracion-costos`: `read` lo ve y `manage` lo cambia. Las dos vistas se
llaman «Ajuste de criterios» en el menú de su área porque irán sumando más reglas.

**Umbral de novedad de las entradas** (`umbral_novedad_entradas`, fracción: 0,01 = ±1 %; de 0 a
0,1). Una entrada cuyo precio queda dentro del umbral de su cotización, hacia arriba o hacia
abajo, es **correcta** y no novedad. Por defecto ±1 %, pedido del área para que las diferencias
menores no se traten como alzas.

- **Reclasificación de las novedades guardadas.** Al cambiar el umbral, todas las novedades que
  la plataforma guarda (no anuladas, con cotización) se ponen del lado que les toca:
  - una que queda dentro del umbral pasa a «Correcta (dentro del umbral)» (`sin_novedad`) y,
    si no tenía motivo, a `resuelta`;
  - una que queda por fuera vuelve a ser diferencia y, sin motivo, a `pendiente`;
  - **un motivo que alguien dio se respeta**: si pide nota crédito, la novedad sigue en
    `espera_nota_credito`.
  - Cada cambio deja el evento `reclasificada` en el historial de la novedad. La respuesta
    dice cuántas se movieron (`reclassified`).
- **El job también reclasifica.** `costs-novelties-sync` relee 45 días y, al terminar, pone del
  lado del umbral vigente las novedades guardadas fuera de esa ventana (`reclassified` en el
  log). Así, la primera corrida después del despliegue resuelve las novedades viejas que
  quedaron dentro del ±1 % sin que nadie toque el umbral.
- **El análisis de entradas** recalcula los estados del periodo en memoria con el umbral nuevo,
  sin volver a leer el DWH. Los valores vigentes se guardan 30 s por proceso.
- **Dónde se guarda:** en las tablas del «Ajuste de criterios» de BI (`cost_parameters` y
  `cost_settings_changes`), con su propia entidad de historial (`parametro_costos`): la pantalla
  de BI no las muestra y esta no muestra las de BI. No hace falta migración: sin valor guardado
  rige el ±1 %.
- **Incremento de costo de BI:** la pantalla muestra, solo lectura, el incremento sobre el costo
  de las listas Generales (`incremento_costo_generales`, 0,4 % hoy). Es el que un comunicado de
  alzas puede sumar a sus precios (ver «Comunicado del alza»).

| Método y ruta | Permiso | Uso |
| --- | --- | --- |
| `GET /settings` | `configuracion-costos` | `{parameters: [{key, label, description, unit, minimum, maximum, value, default, is_default, updated_by, updated_at}], changes, can_manage, general_increment}` |
| `PUT /settings` | `configuracion-costos: manage` | `{values: {clave: valor}, note?}`. Responde lo mismo más `reclassified`. 422 si una clave no existe, un valor está fuera de rango o nada cambia |

**Precios de compra: actual, anterior y antepenúltimo.** La UI los muestra juntos.
- **Actual** (`unit_price`): el de esta entrada.
- **Anterior** (`previous_price`): el de la entrada de compra previa de la misma referencia y
  unidad.
- **Antepenúltimo** (`antepenultimate_price`): el de la entrada previa a la anterior. Antes se
  llamaba `previous_price_2` («hace 2»).
- Las entradas previas se buscan en cualquier bodega y C.O., en orden de fecha, C.O. y línea.
- Los calcula el DWH sobre todo el historial (PR #160 de DWH-MIGRATION-PLATFORM), con las
  columnas `precio_anterior`, `precio_hace_2` y `unidad_medida_id` de
  `consumo.entradas_compras`.
- Mientras la vista no las tenga, la API usa la unidad de inventario del producto y calcula los
  precios anteriores dentro del periodo leído. En ese caso, las primeras compras del periodo
  salen sin precio anterior.
- La respuesta lo indica con `previous_from_warehouse`. La API revisa una vez por hora qué
  columnas tiene la vista, así que el cambio se toma solo después del despliegue.

**Velocidad.** Un periodo se lee del DWH una vez y queda en memoria
`COSTS_ENTRIES_CACHE_SECONDS` (600 s). Filtrar, ordenar y paginar se hace sobre esa copia; el
motivo y la nota crédito de cada línea se leen de la plataforma en cada consulta. El periodo
máximo es `COSTS_ENTRIES_MAX_RANGE_DAYS` (200 días).

## Novedades y notas crédito

Una novedad es una línea de entrada que la plataforma guarda para darle **un motivo** y, si el
motivo lo pide, la **nota crédito** del proveedor. Se copia la línea del DWH en dos casos:
- el job diario la encuentra con novedad;
- alguien le pone motivo desde el análisis, aunque esté dentro del umbral.

**El estado nunca se pone a mano**; sale de lo que tiene la novedad:

| Estado | Cuándo |
| --- | --- |
| `anulada` | el DWH ya no tiene la línea (el documento se anuló en SIESA). No se borra; vuelve si la línea reaparece |
| `resuelta` | tiene nota crédito, o un motivo que no la pide, o dejó de ser novedad antes de tener motivo (se fechó hacia atrás una cotización, o quedó dentro del umbral de «Ajuste de criterios») |
| `espera_nota_credito` | su motivo pide nota crédito y no la tiene |
| `pendiente` | sin motivo |

**Motivos.** Son los 26 del aplicativo anterior, en `cost_reasons`.
- Cuatro piden nota crédito: INCREMENTO NO ANUNCIADO, SOBRECOSTO, DESCUENTO NO APLICADO y ERROR
  FACTURACION PROVEEDOR. Es una propuesta: quien gestiona `novedades-compras` la cambia con
  `PATCH /costs/reasons/{id}`, y las novedades de ese motivo cambian de estado al momento.
- Un motivo inactivo no se puede asignar.

**Nota crédito.** Número, valor y soporte (PDF, PNG o JPG, hasta `COSTS_CREDIT_NOTE_MAX_MB` =
10 MB). El soporte pasa por el mismo filtro de PQRSF: firma del archivo, imagen recodificada y
antivirus.
- **Una nota es única por NIT del proveedor y número** (sin distinguir mayúsculas). Una sola
  nota suele cubrir varias líneas.
- Si el número ya existe para ese proveedor, se reutiliza su soporte y no hace falta adjuntar
  otro (el que se envíe se ignora). Cada novedad guarda su propio valor.
- Al quitarla de la última novedad que la usa, se borra el soporte.
- Cada novedad tiene a lo sumo una nota crédito.

**Job `costs-novelties-sync`.**
- **Cuándo corre:** después de la carga `abastecimiento` del DWH. El respaldo diario corre de
  lunes a viernes.
- **Qué lee:** los últimos `COSTS_NOVELTIES_SYNC_DAYS` (45, la misma ventana que relee el DWH),
  nunca antes de `COSTS_NOVELTIES_START_DATE` (2026-11-01).
- **Qué hace:**
  - guarda las líneas nuevas con novedad;
  - refresca la copia de las que ya estaban;
  - marca `anulada` las que el DWH ya no tiene.
- **Lectura vacía:** si el DWH no devuelve ninguna línea (la vista se está reconstruyendo),
  no anula nada.
- **Desde mayo:** arrancar desde el 2026-05-04 dejaría unas 15.500 novedades pendientes.

## API (`/api/v1/costs`)

| Método y ruta | Permiso | Uso |
| --- | --- | --- |
| `GET /permissions` | abierto | `modules: {clave: {can_read, can_manage}}`, `can_set_reasons` |
| `GET /reasons` | `analisis-entradas` o `novedades-compras` | catálogo de motivos (`include_inactive`) para el desplegable filtrable |
| `PATCH /reasons/{id}` | `novedades-compras: manage` | `{name?, requires_credit_note?, is_active?}` |
| `GET /entries` | `analisis-entradas` | ver abajo |
| `GET /entries/options` | `analisis-entradas` | C.O. y bodegas con entradas en el periodo (`since`, `until`; mismos valores por defecto y tope que `/entries`), para los desplegables. Ver abajo |
| `PUT /entries/{line_key}/reason` | manage de `analisis-entradas` o `novedades-compras` | `{reason_id \| null}`; crea la novedad si no existía; devuelve la novedad |
| `PUT /entries/reason` | manage de `analisis-entradas` o `novedades-compras` | Selección múltiple (2026-11-30): `{line_keys: [...] (hasta 500), reason_id \| null}`. El mismo motivo para todas; las que no eran novedad se leen del DWH en una sola consulta y se guardan. Devuelve `{updated, items}` (las novedades) |
| `GET /novelties` | `novedades-compras` | ver abajo |
| `GET /novelties/options` | `novedades-compras` | C.O. y bodegas de las novedades del periodo (`since`, `until`; sin fechas, de todas), para los desplegables de la bandeja |
| `GET /novelties/{id}` | `analisis-entradas` o `novedades-compras` | novedad con `events` |
| `PUT /novelties/{id}/reason` | manage de cualquiera de las dos | `{reason_id \| null}` |
| `POST /novelties/{id}/credit-note` | `novedades-compras: manage` | multipart `number`, `amount` (pesos, punto o coma decimal), `file`. 201 con la novedad; 409 si ya tiene nota o la entrada se anuló |
| `DELETE /novelties/{id}/credit-note` | `novedades-compras: manage` | quita la nota; devuelve la novedad |
| `GET /novelties/{id}/credit-note/file` | cualquiera de las dos | el soporte; `inline=true` lo muestra en el navegador |

**`GET /entries`.**
- **Periodo:** `since` y `until` (AAAA-MM-DD). Sin ellos, los últimos 30 días hasta hoy. Si el
  periodo termina antes de empezar o pasa del máximo, responde 422.
- **Filtros:**
  - `q`: prefijo de referencia, o texto de la descripción, el documento, la OC o la factura;
  - `status` (`ok`, `novedad`, `sin_cotizacion`) o `novelty=true`;
  - `without_reason=true`: solo las novedades que aún no tienen motivo (2026-11-30);
  - `supplier`: código del proveedor comercial (elegido con `GET /commercial/suppliers`) **o el
    NIT que facturó**, con o sin dígito de verificación y puntos (`890928577`, `890.928.577-1`).
    El mismo parámetro sirve en `GET /novelties`;
  - `co` (`3` y `003` son el mismo), `warehouse` y `reason_id`.
- **Orden:** `sort` es `date`, `difference`, `difference_pct`, `amount`, `sku` o `supplier`,
  con `order` `asc` o `desc` (por defecto, fecha descendente). Las diferencias ordenan por
  tamaño, suban o bajen, y una línea sin cotización siempre queda al final.
- **Página:** `page` y `size` (máximo 200, por defecto 50).
- **Respuesta:**
  - `items`: la línea, más `novelty` (`null`, o `{id, status, status_label, reason_id,
    reason_name, credit_note_number, credit_note_amount}`);
  - `total`, `since`, `until`;
  - `counts: {ok, novedad, sin_cotizacion, total, with_reason}` de toda la búsqueda, antes del
    filtro de estado;
  - `fetched_at`, `previous_from_warehouse` y `threshold`.
- **Campos de la línea:** `line_key`, `entry_date`, `co`, `regional_code`, `regional_name`,
  `warehouse`, `document`, `purchase_order`, `invoice_ref`, `sku`, `description`,
  `supplier_code`, `supplier_name`, `supplier_nit`, `quantity`, `unit`;
  - precios de compra: `unit_price`, `previous_price` y `antepenultimate_price`;
  - cotización: `quotation` (neta de Tasa 1), `quotation_since`, `discount_pct` (Tasa 1, como
    fracción) y `quotation_list_price` (antes de la Tasa 1);
  - `difference` (pesos, contra `quotation`), `difference_pct` (fracción: 0,05 es 5 %),
    `amount` (cantidad × diferencia), `status` y `status_label`.

**Opciones de los desplegables (`GET /entries/options` y `GET /novelties/options`).**
- **Respuesta:** `{cos: [{code, name}], warehouses: [{code, co}]}`, ordenados por código.
  - `name` es la descripción del C.O. en SIESA (`consumo.centros_operacion.descripcion`, por
    ejemplo «CENTRO» o «BARRANQUILLA»). La API la guarda una hora. Si el DWH no responde, usa
    el nombre de la regional de las líneas.
  - Las bodegas van en mayúsculas, con el C.O. al que pertenecen.
- **Entradas:** se leen de la copia en memoria del periodo, así que no vuelven a consultar el
  DWH si la tabla ya cargó ese periodo.
- **Novedades:** se leen de la tabla de novedades, de cualquier estado.
- **Valores:** los `code` sirven tal cual en los filtros `co` y `warehouse`.

**`GET /novelties`.**
- **Filtros:** `status`, `since` y `until` (fecha de la entrada), `supplier`, `co`, `warehouse`,
  `reason_id`, `kind` (`diferencia`, `sin_cotizacion`, `sin_novedad`) y `q` (referencia,
  descripción, documento o número de nota crédito).
- **Orden y página:** `sort` (`date`, `difference`, `difference_pct`, `sku`, `supplier`),
  `order`, `page` y `size`.
- **Respuesta:** `counts` por estado del filtro sin su estado, y `total`.
- **Cada novedad trae:** `line` (los mismos campos de arriba, copiados del DWH), `kind`,
  `status` con su etiqueta, `voided`, `reason`, `reason_by`, `reason_at`, `credit_note` (`{id,
  supplier_nit, number, amount, original_filename, content_type, size_bytes, registered_by,
  registered_at}`), `detected_at` y `updated_at`.

## Fuentes del DWH

| Vista | Uso |
| --- | --- |
| `consumo.entradas_compras` | Líneas de entrada; llave `compra_linea_key` (rowid de SIESA, estable entre cargas). El consecutivo EA se repite entre C.O.: nunca se cruza por documento sin C.O. |
| `consumo.cotizaciones_proveedores` | Todas las activaciones. `fecha_activacion` es medianoche de Bogotá guardada en UTC: se compara en hora de Bogotá |
| `consumo.productos` | Descripción y unidad de inventario |
| `consumo.centros_operacion` | Regional del C.O. del documento (`cod_regional`, `desc_regional`). No se usa `consumo.regionales`, que repite nombres |

El DWH publica estos datos de lunes a sábado hacia las 06:00, con lo movido hasta la noche
anterior. Las anulaciones de documentos con más de 45 días no llegan al DWH.

## Alzas de proveedor

El proveedor informa sus alzas en la plantilla «MAESTRA» del área o, si son pocas referencias,
alguien las digita en un formulario. En los dos casos queda una **solicitud en revisión**.
Quien gestiona `alzas-proveedor` la revisa: corrige líneas o deja alguna por fuera, y luego la
aprueba o la rechaza.

Código: `application/increases.py`, `infrastructure/increase_file.py` (plantilla y lector),
`infrastructure/supplier_items.py` (DWH) y `infrastructure/ledger.py` (paso al acumulado).
Tablas: migraciones `0082_costs_increase_requests` y `0084_costs_regional_scope` (la regional
por fila y el PVP).

### La plantilla MAESTRA

Sigue el archivo del área `MAESTRA 50 - ASCENDER S.A. 23-11-2026.xlsx` (formulario P.17.F.04).

- **Nombre del archivo:** `MAESTRA <código> - <proveedor> <dd-mm-aaaa>.xlsx`.
- **Encabezado:** el del SIG, con el logo, el código P.17.F.04, la versión 01 y la fecha.
- **Instrucciones:** en las filas 4 a 7. Las columnas van en la fila 8, los datos desde la 9 y
  los paneles quedan congelados ahí.
- **Columnas:** las mismas de la MAESTRA, con sus colores.
  - Datos de JDH en gris: fecha, NIT, referencia, proveedor, descripción, unidad de empaque,
    estado, categoría, grupo impositivo y costo anterior.
  - SKU proveedor y EAN en verde: el proveedor los completa.
  - Costo nuevo sin impuesto saludable y PVP en amarillo: lo que el proveedor diligencia.
  - «Regional» después del descuento regular, y al final «Estado» (SI/NO).
- **Fórmulas:** costo anterior y nuevo con impuesto saludable (`costo × (1 + ICUI) + IBUA`),
  variación en pesos y en %, y estado del incremento (SUBIO, BAJO, ESTABLE), con los colores
  del área. Una fila sin costo nuevo queda en blanco; la plantilla anterior la marcaba «BAJO».
- **Listas:** Regional, OBSERVACIONES (DESCONTINUADO, CAMBIO_DE_REFERENCIA, DUPLICADO) y Estado
  (SI/NO). Validaciones de fecha, costo y PVP mayores que 0 y descuento entre 0 % y 100 %.
- **Hoja `Motivos`:** se conserva oculta, como en la plantilla del área.

**La Regional de cada fila (2026-11-24).** La lista tiene `NACIONAL`, las seis regionales
(`ANTIOQUIA`, `BOGOTA`, `PEREIRA`, `BUCARAMANGA`, `CARTAGENA`, `BARRANQUILLA`) y
`RESTO DE REGIONALES`. Cada fila de la plantilla empieza en `NACIONAL`. El costo, el descuento y
el PVP de una fila valen donde dice su Regional:

| La referencia trae | Qué significa | Filas |
| --- | --- | --- |
| `NACIONAL` | El mismo costo en todo el país | 1 |
| Una o varias regionales | Solo esas cambian; las demás conservan su costo | 1 por regional que cambia |
| Una o varias regionales + `RESTO DE REGIONALES` | Esas tienen su costo; todas las demás comparten el de la fila RESTO | 1 por regional distinta + 1 |

Ejemplo: Antioquia sube a 23.000 y las otras cinco a 22.000. Bastan dos filas, ANTIOQUIA y
RESTO DE REGIONALES, en lugar de seis.

Reglas, revisadas por referencia al cargar:
- `NACIONAL` va sola: con otra fila de la misma referencia es un error. Para una regional
  distinta se usa la regional más RESTO.
- Una regional no se repite en la misma referencia.
- `RESTO DE REGIONALES` necesita al menos otra fila con una regional y debe dejar alguna por
  cubrir. Se resuelve contra las demás filas: con ANTIOQUIA y CARTAGENA, cubre BOGOTA, PEREIRA,
  BUCARAMANGA y BARRANQUILLA.
- Una Regional vacía es `NACIONAL`. Acentos y mayúsculas no cuentan («Bogotá», «resto»).

**Otros cambios frente a la MAESTRA del área:**
- **PVP:** la columna «Precio Venta Público sin IVA (PVP)» va después de la Regional. Es
  opcional y la diligencia el proveedor (2026-11-24).
- **ICUI:** sale del producto en SIESA, no de un BUSCARV contra `Motivos`.
- **Productos:** la plantilla trae los activos del proveedor que tienen cotización vigente,
  como la del área. Con ASCENDER (código 50), las 115 referencias del archivo del área
  coinciden con SIESA en SKU proveedor, EAN, grupo impositivo y costo anterior.
- **SKU proveedor:** conserva los ceros a la izquierda (`01080347`). El Excel del área los
  perdía.

**Al cargarla:**
- Las columnas se leen por nombre: el proveedor puede reordenarlas u ocultarlas. Solo son
  obligatorias «Referencia» y «Costo Nuevo sin Impuesto Saludable».
- Cuenta solo una fila con costo nuevo, y debe traer la fecha de incremento.
- Las fórmulas no se usan: la API recalcula los costos con impuesto, la variación y el estado.
- El ICUI y el IBUA que escriba el proveedor ganan sobre los de SIESA.
- Los porcentajes valen como fracción (0,05) o en puntos (5).
- «Estado» = NO deja la línea por fuera.
- **Problemas por fila:** referencia que no es un producto activo del proveedor, Regional
  desconocida o que rompe las reglas de arriba, números ilegibles o porcentajes fuera de rango.
  Se reportan con su fila de la hoja y la descripción del ítem. **Desde el 2026-11-30 no frenan
  la carga:** esa fila queda por fuera y las buenas se cargan. `blocked` solo es verdadero
  cuando no queda nada que guardar.
- **Referencias inactivas:** la que no es un producto activo del proveedor se nombra con la
  descripción de SIESA (o la del libro, «Desc. item», si SIESA no la conoce) y su estado
  (`Inactivo`, `De otro proveedor`, `No existe en SIESA`), y se guarda como novedad de proveedor
  (ver abajo).
- **Filas marcadas por el proveedor:** una fila con OBSERVACIONES de la lista (DESCONTINUADO,
  CAMBIO_DE_REFERENCIA, DUPLICADO) es una novedad del proveedor. Si no trae costo nuevo o trae 0
  (el «-100 %» de un descontinuado), es solo eso y no un error; si trae un costo válido, además
  carga su alza.

### Novedades de proveedor (2026-11-30)

Lo que la MAESTRA dice además de las alzas queda aparte, en `cost_supplier_novelties`
(migración `0101`). Es insumo para:
- ver las referencias que JDH descodificó;
- avisar a Comercial;
- que la plataforma de pedidos y el e-commerce dejen de ofrecer el producto descontinuado, o lo
  oculten cuando su inventario quede en 0. Esa integración se hace aparte; la lista ya está
  disponible.

**Tipos de novedad:**
- `referencia_inactiva` («Referencia inactiva en JDH»): una fila con una referencia que no es un
  producto activo del proveedor.
- `novedad_proveedor` («Novedad del proveedor»): una fila que el proveedor marcó en
  OBSERVACIONES.

**Cómo se guardan:**
- Hay una fila por proveedor + referencia + tipo. Una MAESTRA posterior que la reporta de nuevo
  la refresca: observación, descripción (sin perder la que tenía), estado, solicitud, archivo,
  fila y última fecha. `times_reported` la cuenta.
- Se guardan al aplicar la carga, aunque el libro no cargue ninguna alza; en ese caso quedan sin
  solicitud. Una simulación las lista en `novelties` sin guardarlas.
- Las ve y las descarga quien lee `alzas-proveedor`.

### Revisión y paso al acumulado

- **Revisión:** mientras está `en_revision`, cada línea se corrige (costo nuevo, fecha,
  descuento, PVP, observación) o se deja por fuera (`accepted: false`). La Regional no se
  edita: si está mal, se rechaza y se vuelve a cargar.
- **Aprobar:** cada línea aceptada se escribe en el acumulado (`product_price_increases`), una
  fila por regional, como en el libro del área:
  - `NACIONAL` es una fila con regional NACIONAL;
  - una regional es una fila con esa regional;
  - `RESTO DE REGIONALES` es una fila por cada regional que cubre, con el mismo costo.
- **Qué lleva cada fila:**
  - `source = solicitud` y `request_line_id`, para saber de dónde vino;
  - fecha de notificación = día en que se creó la solicitud;
  - sin fecha de SIESA, así que el cotizador la toma como alza pendiente;
  - margen = margen Lista 1 del maestro de márgenes;
  - precio = costo nuevo con impuesto saludable / (1 − margen), redondeado al centavo;
  - en las observaciones: el descuento regular, el PVP sin IVA y, para RESTO, las regionales
    que cubrió.
- **Llave del acumulado:** referencia + fecha de incremento + fecha de notificación + regional,
  salvo cuando la regional es NACIONAL o está vacía. Así las filas nacionales conservan su llave
  de antes (migración `0084`). Una solicitud aprobada el mismo día con la misma fecha y regional
  actualiza esa fila.
- **Aviso a otras áreas (2026-12-14):** al aprobar, la plataforma envía el aviso
  `costos.alza-aprobada` a las áreas que TI asignó (por defecto, Comercial). Lo recibe quien puede
  leer `acumulado-alzas`, `productos-alzas` o `productos-cambios-precio` en esa área (en Comercial,
  todos sus miembros desde el 2026-12-18); quien aprobó no lo recibe. El aviso dice
  «Alza de precios: {proveedor}» y «N productos, vigencia desde dd/mm/aaaa» (la fecha de incremento
  más temprana). Si el aviso falla, solo queda en el log y la aprobación se conserva
  (`docs/notifications.md`).
- **Rechazar:** exige el motivo, y nada llega al acumulado.

### Comunicado del alza (2026-11-25)

Una vez SIESA tiene los costos nuevos (el lote de cargue confirmado en el acumulado, ver
[`alzas-precios.md`](alzas-precios.md)), el área envía por correo el **comunicado**: el libro
`Comunicado Alza de precios proveedor <dd-mm-aaaa>.xlsx`, como el del área del 2026-11-18.

- **Qué solicitudes:** las que se eligen una a una, o todas las aprobadas (de un proveedor),
  como en el cotizador.
- **Qué filas (desde el 2026-11-30, para avisar con tiempo):**
  - una por línea aprobada, **esté o no cargada en SIESA**. «Estado SIESA» dice `Cargada en
    SIESA` o `Pendiente de cargue`, y `X-Notice-Pending` cuenta las pendientes. Antes solo
    salían las cargadas;
  - después, una por cada novedad del proveedor (DESCONTINUADO …) que reportaron las solicitudes
    elegidas, con «Estado SIESA» = `Novedad del proveedor` y la observación en «Analisis»
    (`X-Notice-Novelties`).
  - 422 solo si no hay ni alzas aprobadas ni novedades. `X-Notice-Skipped` queda en 0 por
    compatibilidad.
- **Columnas:** «Fecha de incremento» (la del proveedor), «Fecha de actualizacion Sistema» (el
  día del cargue; vacía si está pendiente), «Estado SIESA», «Referencia», «PROVEEDOR»
  (`50 - ASCENDER S.A.`), «Desc. Item», «Variacion %», «Analisis» (SUBIO, BAJO, ESTABLE, o la
  observación de la novedad) y «Precio Nuevo» (el precio Lista 1 del acumulado, calculado al
  aprobar). Las alzas van por proveedor y referencia, y las novedades al final.
- **Comunicado solo de novedades:** desde la pantalla de novedades, `POST
  /costs/supplier-novelties/notice` genera `Comunicado novedades proveedor <dd-mm-aaaa>.xlsx`
  con el mismo formato.
- **Dos cambios frente al archivo del área:** la fecha va `dd/mm/aaaa` (la del área era
  `mm-dd-yy`) y la variación lleva dos decimales (2,34 % y no 2 %).
- **Sumar el 0,4 % del cotizador (2026-12-09).** Con `add_cost_increment: true`, «Precio Nuevo»
  se calcula de nuevo con el incremento de costo de las listas Generales que BI fija en «Ajuste
  de costos» (0,4 % hoy): costo nuevo (con impuesto saludable) × 1,004 / (1 − margen Lista 1).
  Sin la opción sale el precio que guardó la aprobación. El encabezado `X-Notice-Increment` dice
  el incremento aplicado.
- **Alzas que no vinieron de un proveedor:** el mismo comunicado sale desde el Análisis de alzas
  del acumulado, para las referencias que se elijan allí (ver
  [`alzas-precios.md`](alzas-precios.md#comunicado-y-lote-de-cargue-desde-el-análisis)).
- Lo genera quien lee `alzas-proveedor`.

### Soporte del alza (2026-11-24)

La solicitud guarda el soporte del proveedor: la carta o el correo del alza.

- **Cuándo:** al cargar la MAESTRA (campo opcional `support` del mismo formulario) o después,
  mientras está en revisión (`PUT /{id}/support`). Así lo recibe también una solicitud digitada a
  mano. Uno por solicitud: otro lo reemplaza y el anterior se borra del bucket.
- **Qué archivos:** PDF, PNG, JPG, WEBP, Excel (xlsx, xls) o Word (docx, doc), hasta 10 MB
  (`COSTS_INCREASE_SUPPORT_EXTENSIONS`, `COSTS_INCREASE_SUPPORT_MAX_MB`). Pasan por el mismo
  filtro que las notas crédito: el contenido debe corresponder a la extensión, las imágenes se
  recodifican y todo pasa por el antivirus. Una simulación solo revisa tipo y tamaño.
- **Dónde:** en el bucket, bajo la carpeta del área:
  `areas/<COSTS_AREA_SLUG>/costos/alzas/<solicitud>/soporte-<id>.<ext>` (`abastecimiento` por
  defecto), con nombre, tipo, tamaño, quién y cuándo en `cost_increase_requests.support_*`
  (migración `0088`).
- **Quién:** lo adjunta o lo quita quien gestiona `alzas-proveedor`, solo en revisión; una
  solicitud decidida conserva el suyo. Lo descarga cualquiera que lea `alzas-proveedor`.

### API (`/api/v1/costs/increase-requests`, clave `alzas-proveedor`)

`read` basta para consultar y descargar; todo lo que cambia algo exige `manage`.

| Método y ruta | Uso |
| --- | --- |
| `GET /items?supplier_code=&q=` | Productos activos del proveedor con su costo anterior, para el formulario |
| `GET /template?supplier_code=` | La MAESTRA del proveedor (`Content-Disposition` con el nombre del área) |
| `POST /upload?supplier_code=&apply=` | Multipart `file` (y `note` y `support` opcionales). Sin `apply`, simula. Devuelve `{applied, blocked, supplier_code, rows_read, lines, issues[{row_number, sku, problem, description}], request_id, novelties[{sku, kind, kind_label, description, observation, item_state, row_number}], novelties_recorded}`. Las filas con problemas quedan por fuera y las buenas cargan |
| `POST /` | Formulario manual: `{supplier_code, note?, lines: [{sku, new_cost, increased_on, regional? (NACIONAL por defecto), public_price?, supplier_sku?, ean?, icui_pct?, ibua?, regular_discount_pct?, observation?}]}`. Una referencia puede ir en varias líneas con regionales distintas. 201 con la solicitud |
| `GET /?status=&supplier=&page=&size=` | Solicitudes, la más reciente primero, con `counts` por estado |
| `GET /{id}` | Solicitud con `lines` |
| `GET /{id}/file` | El libro que devolvió el proveedor |
| `POST /notice` | `{request_ids: [...]}` o `{all: true, supplier?}`, y `add_cost_increment?` (suma el 0,4 % a los precios): el comunicado (`.xlsx`) con las líneas aprobadas (cargadas o pendientes de SIESA) y las novedades del proveedor de esas solicitudes. Encabezados `X-Notice-Rows`, `X-Notice-Pending`, `X-Notice-Novelties`, `X-Notice-Increment` (con la opción; y `X-Notice-Skipped` en 0). 422 si no hay nada que comunicar |
| `GET /{id}/support?inline=` | El soporte (`inline=true` lo abre en el navegador). 404 sin soporte |
| `PUT /{id}/support` | Multipart `file`: adjunta o reemplaza el soporte (`manage`, en revisión). 409 si ya se decidió; 422 si el archivo no sirve |
| `DELETE /{id}/support` | Quita el soporte (`manage`, en revisión) |
| `PATCH /{id}/lines/{line_id}` | `{accepted?, new_cost?, increased_on?, regular_discount_pct?, public_price?, observation?}` |
| `POST /{id}/approve` | `{note?}` |
| `POST /{id}/reject` | `{note}` (obligatorio) |

**Cada línea trae:**
- **Ítem:** `sku`, `supplier_sku`, `ean`, `description`, `pack_factor`, `category`,
  `tax_group`, `icui_pct`, `ibua`.
- **Costos:** `old_cost`, `old_cost_with_tax`, `new_cost`, `new_cost_with_tax`,
  `variation_amount`, `variation_pct` (fracción), `change` (`subio`, `bajo`, `estable`) y
  `change_label`.
- **Lo que envió el proveedor:** `increased_on`, `regular_discount_pct`, `regional`
  (`NACIONAL`, una regional o `RESTO DE REGIONALES`), `public_price` (PVP sin IVA) y
  `observation`.
- **Alcance:** `regionals`, las regionales que cubre la línea (las seis para NACIONAL; las que
  no nombran las otras líneas de la referencia para RESTO).
- **Revisión:** `accepted`, y `ledger_id` una vez aprobada.

El acumulado (`GET /commercial/price-increases`) ahora trae `source` y `request_line_id`.

### API de las novedades de proveedor (`/api/v1/costs/supplier-novelties`, clave `alzas-proveedor`)

| Método y ruta | Uso |
| --- | --- |
| `GET /?supplier=&kind=&observation=&q=&since=&until=&page=&size=` | Las novedades, la última reportada primero. `kind` es `referencia_inactiva` o `novedad_proveedor`, `observation` p. ej. `DESCONTINUADO` (la lista de descontinuados para pedidos y e-commerce), `q` busca por referencia o descripción, y `since`/`until` filtran por el último reporte. Trae `counts` por tipo del filtro sin el tipo |
| `POST /notice` | `{ids: [...]}` o los mismos filtros sin `ids`: `Comunicado novedades proveedor <dd-mm-aaaa>.xlsx` (hasta 2.000), con los encabezados `X-Notice-*` |

**Cada novedad trae:** `id`, `supplier_code`, `supplier_name`, `sku`, `kind`, `kind_label`,
`description`, `observation`, `item_state`, `request_id`, `file_name`, `row_number`,
`first_reported_on`, `last_reported_on`, `times_reported`, `reported_by` y `updated_at`.
