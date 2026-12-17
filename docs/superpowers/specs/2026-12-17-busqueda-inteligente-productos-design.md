# Búsqueda inteligente de productos y maestro de nombres comerciales

Fecha: 2026-12-17. Repos: API (`JDH-INTERNAL-PLATFORM-API`) y UI (`JDH-INTERNAL-PLATFORM`).
Plan: [`2026-12-17-busqueda-inteligente-productos.md`](../plans/2026-12-17-busqueda-inteligente-productos.md).

## Intención

Un cliente, sobre todo uno **nuevo**, manda su listado de productos en un Excel, TXT, Word o PDF,
escrito a su manera: «Arroz x25kg, Azúcar x5kg, Aceite de oliva…». Hoy el asesor busca cada
producto a mano en el maestro para armar la cotización. El buscador actual solo encuentra por SKU
exacto o por un trozo literal del nombre (`list_products` del maestro comercial).

Objetivos:

1. El asesor sube el archivo dentro de una cotización. La plataforma cruza cada renglón contra el
   maestro (búsqueda local + API de Claude con los créditos del plan Team) y propone las
   referencias con la cantidad ya convertida. Lo confirmado entra a la cotización con el motor
   actual.
2. La plataforma mantiene un **nombre comercial** por referencia, propuesto por Claude y revisado
   por personas. Alimenta la búsqueda y deja lista la propuesta de renombre para SIESA
   (iniciativa aparte).

## Estado del maestro de productos (medido el 2026-12-17)

Sobre las 9.710 referencias activas de `consumo.productos` y sus ventas desde el 2026-06-17.

| Problema | Activas | Ejemplo |
| --- | --- | --- |
| Nombre en el límite de 40 caracteres de SIESA | 2.921 (30 %) | `Plato Hondo 27.6BeiEnvPA1930982606TAL C6` |
| Palabras pegadas | 2.856 (29 %) | `Aceite DeOliva Extravirgen TrofeoPetx1Lt` |
| Código del proveedor dentro del nombre | 2.853 (29 %) | `Toalla Mano Nat Roll 6ux100m 73689` |
| La marca del maestro no aparece en el nombre | 55 % | vajilla 99 %, cubiertos 81 %, congelados 77 %, despensa 25 % |
| Sin peso ni volumen en el nombre | 4.056 (42 %) | `Escoba Suave Repuesto`, `Bolsa Negra 61x86 10u Inv JDH C 0.8` |
| Prefijos (`Prom`, `Est`, `Rpto`, `Serv.`, `Kit`, `Combo`) | 493 | `Prom Tapa DomBruteOrgaVerde 121L 2163627` |
| Nombres duplicados exactos | 21 grupos (42 SKU) | |
| Se venden por kilo (`KL`) | 156 | `Panela Reg.San Valentin Empacada xPar Kl` |

Entre los 500 más vendidos (72 % de las líneas de venta): 18 % en el límite de 40, 3 % con código
del proveedor y 32 % sin peso ni volumen (papeles, bolsas y guantes se miden en metros, cm o
calibres). Las 2.000 más vendidas son el 96 % de las líneas.

Problemas para la búsqueda:

1. **La presentación del cliente suele ser el empaque.** «Arroz x25kg» no existe: existe
   `Arroz Flor Huila Vitaminas x1kg` con factor de empaque 25. «Azúcar x25kg» es un bulto
   (`Azucar Comun Bca Sx25kg`, `Azucar Mayaguez x25kg`) o una caja de 25 × 1 kg
   (`Azucar Manuelita x1kg`). «Azúcar x5kg» no existe en ninguna forma (hay x1kg, x5Lb = 2,5 kg,
   x2500g, x10kg y x25kg).
2. **La unidad de inventario a veces ya es un paquete:** `Harina Tres Castillos 6x2.5kg` pesa
   15 kg; `Azucar Bl Incauca Tubipakx200x5g` son 200 sobres.
3. **No todo número es presentación:** «70x90» (cm), «Cal1.8» (calibre), «25x25x200u»
   (servilleta de 25 × 25 cm por 200), «C6» (caja de 6 en vajilla; otra cosa en guantes).
4. **La marca del maestro no es confiable:** `Aceite Mestre Girasol x5000cc` tiene marca
   GIRASOLI; `Aceite Mestre Soya Bidon x20Lt`, R.B.D.; `Panela Reg.San Valentin`, SAN ROQUE; los
   dos Wypall más vendidos tienen marcas distintas.
5. **Abreviaturas sin estándar:** blanca = Bl, Bca, Blanc, Blnc; Serv. = servilleta; Ph = papel
   higiénico; Vid, Pet y Lat = envase; C/, S/.

Lo que sí ayuda (columnas de `consumo.productos`):

| Columna | Llena | Uso | ¿La copia hoy la plataforma? |
| --- | --- | --- | --- |
| `peso` (kg por unidad de inventario, bruto) | 99,9 % | Valida la presentación. Coincide con el nombre en el 78 % de los que traen kg o g; 564 no cuadran | No |
| `factor_empaque` | 65 % | Unidades por caja o bulto | Sí (`pack_factor`) |
| `unidad_empaque_id`, `peso_empaque` | 65 % | Tipo de empaque (C25, B10) y su peso | No |
| `codigo_barras_principal` | 88 % | Atajo por código | Sí (`main_barcode`) |
| `descripcion_corta` | 100 % | Casi siempre el código del proveedor: atajo por código | No |
| `volumen` | 98 % | En m³, bruto; solo orienta | No |

La libra es de 500 g: `Arroz Caribe xlb` pesa 0,5 y `Azucar Manuelita Bolsa x5Lb` pesa 2,5.

## Decisiones

| Tema | Decisión |
| --- | --- |
| Dónde vive la búsqueda | Dentro del Cotizador, sobre una cotización en borrador o en corrección |
| Sin marca | Pensado para clientes nuevos: se acota a los productos con más venta general de la compañía |
| Modelo | La búsqueda local hace el trabajo pesado; Claude solo interpreta y desempata. Modelo por variable de entorno, `claude-haiku-5-5` por defecto |
| Reglas | Fijas en el código y en la instrucción a Claude. Cada coincidencia confirmada se guarda como equivalencia, y la próxima vez no gasta créditos |
| Vectores | No en la primera entrega. Se agregan solo si la evaluación muestra que el producto correcto no aparece entre los candidatos por sinónimos |
| Nombres | La plataforma mantiene el nombre comercial de cada referencia: Claude lo propone, una persona lo aprueba y la sincronización diaria nunca lo pisa. El nombre de SIESA no se toca |
| Quién aprueba | Módulo nuevo `productos-nombres`: `manage` para BI y Abastecimiento, `read` para Comercial. Ningún rol ve costos ni márgenes en esa vista |
| Renombre en SIESA | Iniciativa aparte del área de datos maestros. La plataforma solo entrega la propuesta (exportable) |
| Taxonomía | No se crea una paralela. El **grupo del catálogo web** (`jdh-catalogo-api`, 238 grupos) es el padre: los sustitutos nunca cruzan de grupo. El **tipo de producto** del nombre comercial es un nivel más fino debajo del grupo |
| Grupo del catálogo | Llega por CSV (por `producto_key`) que BI importa en la plataforma. No se lee la base del catálogo |

## Arquitectura

Dos piezas:

- **Maestro de nombres** en el módulo que ya tiene el maestro de productos
  (`app/modules/commercial_masters`), porque es un dato del producto y lo usarán otros módulos.
- **Búsqueda del listado** en un módulo nuevo, `app/modules/product_matching` (el servicio del
  cotizador ya pesa 189 KB), con endpoints bajo `/quotations/{id}/product-matches`. Lee los
  productos, los nombres y las ventas por los servicios de sus módulos, no por sus tablas
  ([`module-guideline.md`](../../module-guideline.md)).

**Cada día, después de la carga del DWH** (secuencia `reporte_ventas`, datos listos hacia las
07:56):

| Tarea | Ya existe | Qué hace |
| --- | --- | --- |
| `commercial-sync-products` | Sí; se amplía | Vuelve a leer `consumo.productos` completo. Se le agregan `peso`, `volumen`, `peso_empaque`, `unidad_empaque_id` y `descripcion_corta`. Nunca toca los nombres comerciales (igual que hoy con los márgenes) |
| `product-names` | Nueva, justo después en el registro | Detecta las referencias activas sin nombre o cuyos datos de SIESA cambiaron (huella), pide la propuesta a Claude, la valida y la guarda como `borrador`. Marca `desactualizado` un nombre aprobado cuyos datos cambiaron |
| `product-search-index` | Nueva, después de `product-names` y `sales-margins-sync` | Reconstruye el índice de búsqueda |

El worker de tareas corre una a la vez y en el orden del registro ([`jobs.md`](../../jobs.md)),
así que el orden queda garantizado. Si el DWH no dispara, el respaldo de las 10:00 las corre.

**Por cada listado:**

| Etapa | Quién | Qué hace |
| --- | --- | --- |
| 1. Leer el archivo | código | xlsx con openpyxl; txt y csv directo; docx con python-docx. El PDF va a Claude como documento, así sirve también escaneado |
| 2. Atajos sin IA | código | SKU, código de barras, `descripcion_corta`, `sku_proveedor` o una equivalencia ya confirmada |
| 3. Interpretar | Claude, 1 llamada por cada 150 renglones | Producto, marca, presentación, cantidad pedida y su unidad («bultos», «cajas», «kg») y términos de búsqueda en el vocabulario del maestro |
| 4. Candidatos | código (Postgres) | Hasta 8 por renglón, puntuados por texto, marca, presentación en sus tres niveles y popularidad |
| 5. Aceptar o desempatar | código; Claude solo en los dudosos | Un ganador claro queda `exacta` sin IA. Los dudosos van a Claude en lotes de 25 con sus candidatos; solo puede elegir entre los SKU enviados |
| 6. Revisión | asesor | Confirma, cambia o descarta. Lo confirmado entra con la cantidad convertida a unidades de inventario y se guarda la equivalencia |

## El nombre comercial

Gramática:

```
<Producto y variante>, <Marca>, <Presentación>[, <Especificación>]
```

| Segmento | Qué lleva | Reglas |
| --- | --- | --- |
| 1. Producto y variante | Tipo de producto genérico y lo que lo distingue | Sin marca, sin abreviaturas, con tildes |
| 2. Marca | Marca comercial del empaque | La que ve el cliente, no el fabricante legal |
| 3. Presentación | Envase + contenido de una pieza, y `× piezas` si lo facturado trae varias; o `unidad` | Unidades `g`, `kg`, `ml`, `L`, `und`, `m`; espacio antes de la unidad; coma decimal |
| 4. Especificación (opcional) | Medidas, talla, calibre, color | `cm`, `mm`, `talla`, `calibre` |

- Los segmentos se separan por «, »; un decimal («2,5») no lleva espacio y no se confunde.
- Sin códigos del proveedor (5 o más dígitos seguidos), sin prefijos (`Prom`) y sin las
  abreviaturas de la lista prohibida (Bl, Bca, Negr, Serv., Ph, Rpto…). Máximo 100 caracteres.
- La promoción no va en el nombre: es un campo aparte (`is_promotion`).

| Hoy en SIESA | Nombre comercial |
| --- | --- |
| `Azucar Manuelita x1kg` | Azúcar blanca, Manuelita, bolsa 1 kg |
| `Azucar Bl Incauca Tubipakx200x5g` | Azúcar blanca en sobres, Incauca, sobre 5 g × 200 |
| `Azucar Comun Bca Sx25kg` | Azúcar blanca común, Incauca, bulto 25 kg |
| `Aceite Mestre Girasol x5000cc 5573` | Aceite de girasol, Mestre, garrafa 5 L |
| `Harina Tres Castillos 6x2.5kg` | Harina de trigo, Tres Castillos, bolsa 2,5 kg × 6 |
| `Toalla Mano Nat Roll 6ux100m 73689` | Toalla de manos natural en rollo, Familia, rollo 100 m × 6 |
| `Bolsa BasuraNegrTaskRollo70x90Cal1.8x10u` | Bolsa de basura negra, Task Pro, rollo 10 und, 70 × 90 cm calibre 1,8 |
| `Plato Hondo 27.6BeiEnvPA1930982606TAL C6` | Plato hondo beige, Corona, unidad, 27,6 cm |

**Estados de un nombre:**

| Estado | Cuándo | Lo cambia |
| --- | --- | --- |
| `sin_nombre` | La referencia activa aún no tiene propuesta (implícito: no hay fila) | – |
| `borrador` | Claude lo propuso, o se importó sin aprobar | La tarea `product-names` lo regenera si cambian los datos de SIESA |
| `aprobado` | Una persona lo aprobó, tal cual o editado | Nunca lo cambia una tarea |
| `desactualizado` | Estaba aprobado y cambiaron los datos de SIESA (nombre, marca, peso, empaque) | Se conserva el aprobado y se guarda al lado la propuesta nueva; una persona decide |

La búsqueda usa el aprobado; si no hay, el borrador; si no hay, el nombre de SIESA con el lector
de presentaciones.

Además del texto, cada nombre guarda los segmentos ya separados y los campos que la búsqueda
necesita: `product_type`, `variant`, `brand`, `container`, `content_amount`, `content_unit`,
`pieces`, `specification`, `synonyms` (3 a 6, no se exportan a SIESA), `codes` detectados,
`is_promotion` y los avisos de calidad. Al aprobar o editar se recalculan desde el texto con el
validador de la gramática: la persona no llena campos sueltos.

## La presentación en tres niveles

| Campo | Qué es | `Azucar Manuelita x1kg` | `Harina Tres Castillos 6x2.5kg` | `Azucar Bl Incauca Tubipakx200x5g` | `Bolsa BasuraNegrTaskRollo70x90Cal1.8x10u` |
| --- | --- | --- | --- | --- | --- |
| `content` | contenido de una pieza | 1 kg | 2,5 kg | 5 g | 1 und |
| `pieces` | piezas por unidad de inventario | 1 | 6 | 200 | 10 |
| `unit_total` | contenido × piezas | 1 kg | 15 kg | 1 kg | 10 und |
| `pack_factor` | unidades por caja o bulto | 25 | – | 10 | 24 |
| `pack_total` | `unit_total` × `pack_factor` | 25 kg | – | 10 kg | 240 und |
| `specification` | medidas que no son presentación | – | – | – | 70 × 90 cm, calibre 1,8 |

Las unidades se normalizan a `g`, `ml`, `und` y `m`; 1 lb = 500 g y 1 cc = 1 ml.

| Lo pedido coincide con | Nivel | Marca en el candidato | Conversión de la cantidad |
| --- | --- | --- | --- |
| `unit_total` | `unidad` | – | 1 a 1 |
| `pack_total` | `empaque` | `por_empaque` («caja de 25 × 1 kg») | cantidad × `pack_factor` |
| `content` con `pieces` > 1 | `pieza` | `por_pieza` | cantidad ÷ `pieces`, hacia arriba y avisado |
| nada (tolerancia 2 %) | `cercana` | `otra_presentacion` | no se convierte; el asesor decide |

- «x25kg» nunca coincide con «x5kg», ni «x5kg» con «x5Lb».
- Sin coincidencia exacta, se ofrecen las presentaciones más cercanas del mismo producto con aviso
  («no hay x5kg; hay x5Lb (2,5 kg) y x10kg»).
- Una referencia que se vende por kilo (`KL`) recibe la cantidad en kg.

Ejemplo: «10 bultos de arroz x25kg» con `Arroz Flor Huila Vitaminas x1kg` (factor 25) da nivel
`empaque` y 250 unidades de inventario («10 × caja de 25 × 1 kg = 250 unidades»).

## Reglas del cruce

- **Marca:** se busca en el nombre de SIESA, en la marca del nombre comercial, en `marca`, en
  `fabricante` y en el proveedor comercial. Así «Mestre» encuentra
  `Aceite Mestre Girasol x5000cc` aunque su marca sea GIRASOLI. Si esa marca no está, se ofrecen
  alternativas con `otra_marca`, nunca como exactas.
- **Sin marca:** solo productos activos con venta en los últimos 6 meses, ordenados por líneas de
  factura de toda la compañía (`sales_daily`, que ya sincroniza `sales-margins-sync`). El más
  vendido queda preseleccionado. Uno sin venta reciente solo aparece si no hay nada más, con
  `sin_venta_reciente`.
- **Grupo del catálogo:** un renglón sin marca nunca mezcla grupos. Una referencia sin grupo
  funciona igual, sin esa restricción.
- **Variantes y promociones:** las referencias promocionales y las variantes poco vendidas de un
  mismo producto (`Aceite Super Fry x20Lt`, `… Manos Verdes`, `… P18Lt-Lle20Lt`) van después,
  salvo que el cliente escriba la variante. Llevan `promocion` cuando aplica.
- **Códigos del proveedor:** salen del texto de búsqueda y se usan solo como atajo por código.
- **Datos dudosos:** una referencia con avisos de calidad (peso o empaque que no cuadran) no puede
  ser `exacta` por presentación; se ofrece con `revisar_datos`.
- **Nada entra solo:** siempre confirma el asesor, también las `exacta`.
- **Solo referencias activas.** Una equivalencia que apunta a una referencia inactiva se ignora.
- **Claude nunca inventa:** un SKU que no estaba entre los candidatos enviados se descarta.
- **Sin IA sigue funcionando:** si la API de Claude falla o se acaban los créditos, xlsx, txt, csv
  y docx se cruzan solo con la búsqueda local; un PDF responde «no disponible por ahora».

## Qué sale hacia Anthropic

- Del listado: el contenido del archivo del cliente. El archivo no se guarda en disco ni en base de
  datos.
- Del maestro: SKU, nombre, marca, fabricante, proveedor, categoría, línea, sublínea, peso,
  volumen, factor y unidad de empaque.
- Nunca costos, precios, márgenes, apoyos ni datos del cliente de la plataforma.

## Categorización del catálogo web

El catálogo web (`jdh-catalogo-api`) clasifica cada producto en categoría → subcategoría → grupo
(13, 63 y 238), con origen (`propuesta`, `regla`, `manual`), confianza y revisión humana.

- **Llave:** `producto_key`, el mismo hash del DWH que la plataforma ya guarda en
  `products.producto_key`.
- **Cobertura (base local del catálogo, 2026-12-17):** 9.663 de 9.684 activos clasificados
  (99,8 %); 21 sin fila y 50 con `needs_review`.
- **El grupo no es el tipo de producto:** unos grupos son genéricos (Arroz, 61 activos; Azúcar, 48;
  Papel higiénico, 57) y otros son amplios (Platos, 572; Salsas, 479, con tomate y soya;
  Condimentos y especias, 213; Servilletas, 147, con servilletas y dispensadores; Aceites
  líquidos, con girasol, oliva y soya).
- **Uso:** el grupo restringe los sustitutos en la búsqueda y va como contexto a Claude al proponer
  el nombre; `product_type` es un nivel más fino dentro del grupo.
- **Acceso:** CSV por `producto_key` (sku, categoría, subcategoría, grupo, `source`,
  `confidence`, `locked`, `needs_review`) que genera el catálogo y BI importa en la plataforma.
  No se usa `data/categorizacion/asignaciones-v3.csv` del catálogo: es la carga inicial y está
  desactualizado.
- **Títulos SEO:** el nombre comercial aprobado podría alimentar el `seoTitle` del catálogo, pero
  falta decidir quién es dueño del texto editorial. Fuera de este alcance.

## Coordinación con «Ajuste de márgenes» (API #222)

La rama `feat/supplier-margins` (migración `0133_margin_rules`) toca el mismo maestro de
productos. Acuerdos del 2026-12-17:

- #222 se fusiona primero. La primera entrega de este plan rebasa sobre master después y toma
  `0134` (se confirma con `alembic heads` al abrir).
- #222 toca en el maestro de productos solo `ProductModel.margin_rules`, un recálculo de márgenes
  dentro de `MasterSyncService` después de sincronizar productos, la edición y la plantilla de
  márgenes, y `ProductResponse.margin_rules`. No toca `_PRODUCT_COLUMNS` ni
  `mapping.product_row`, así que las columnas nuevas de este plan no chocan.
- Si el recálculo de márgenes falla, la sincronización no se da por fallida: `product-names` corre
  igual.
- Los nombres van en una tarea aparte, no dentro de la sincronización.
- La normalización de texto se importa de `commercial_masters.domain.margins.normalize`.
- En el router del maestro comercial este plan solo agrega `commercial_name` y `name_status` a
  `ProductResponse`; lo demás va en un router aparte.
- `app/core/rate_policy`: el segundo en fusionar lo regenera.
- La UI del maestro de productos (pestaña «Nombres» y márgenes de solo lectura) la lleva una sola
  sesión de UI, en ramas aparte que se fusionan después de sus PR de API.

## Iniciativa aparte: nombre comercial en SIESA

Propuesta para el área de datos maestros (Compras, BI o quien corresponda). No le compete a la
plataforma ni bloquea la búsqueda. Lo que este diseño sí deja listo es **la base**: el maestro de
nombres, con los nombres revisados y su exportación.

- **La idea:** crear **un solo campo** en SIESA, «Nombre comercial», con la gramática de este
  documento, y cargar en él los nombres aprobados en la plataforma.
- **Sin campos nuevos, limpiando los que ya existen:** `factor_empaque` y `unidad_empaque_id` al
  100 % de las activas (hoy 65 %); `marca` corregida donde contradice el nombre (Mestre/GIRASOLI,
  San Valentin/SAN ROQUE). El reporte de calidad lista los casos.
- **Quién se beneficia:** la búsqueda, la oferta al cliente del Cotizador, el catálogo web (que
  hoy redacta a mano sus títulos SEO), Power BI y PQRSF.
- **Camino sugerido:** revisión en la plataforma por prioridad de venta (las 2.000 más vendidas son
  el 96 % de las líneas) → exportación → carga en SIESA por plano, si el campo lo admite → el DWH
  lo expone en `consumo.productos` → la creación de referencias nuevas en SIESA exige el campo.
- **Por confirmar con SIESA y el DWH:** qué campo, cuántos caracteres admite, si se carga por
  plano y cuándo llega a `consumo.productos`.

## Pendientes

- Visto bueno de la empresa para enviar listados de clientes y datos del maestro a Anthropic.
- Vincular la organización de Claude Console al plan Team y abrir la salida HTTPS del servidor
  hacia `api.anthropic.com`.
- Los 3 a 5 listados reales de clientes para la evaluación.
- Pedir el CSV de grupos al catálogo web cuando la importación exista, y de nuevo cuando BI quiera
  refrescarlo.
- Corregir en SIESA lo que señale el reporte de calidad: lo decide y ejecuta el área de datos
  maestros; la plataforma no escribe en SIESA.

## Fuera de alcance

Búsqueda por vectores, fotos o capturas de pantalla, glosario editable por BI, equivalencias por
cliente, el nombre comercial en la oferta al cliente, el maestro de productos y PQRSF, y el
`seoTitle` del catálogo web.
