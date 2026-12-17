# Ajuste de márgenes: margen por proveedor con excepciones

Fecha: 2026-12-17. Fuente: `Maestro Margen nuevo.xlsx`, hoja «Margen Proveedor».

## Por qué

Hoy cada producto tiene sus márgenes por canal cargados a mano con una plantilla en el maestro de
productos. Un producto nuevo queda sin margen hasta que alguien lo carga, y el mismo margen se
repite producto por producto. BI define el margen por **proveedor** y unas pocas **excepciones**;
la plataforma debe calcular el margen de cada producto a partir de eso y mantenerlo al día sola.

## Objetivos

- El margen de cada producto sale del margen de su proveedor por canal, corregido por excepciones.
- Se recalcula solo: tras cada sincronización del maestro de productos y tras cada cambio de un
  margen de proveedor o de una excepción.
- Los productos cuyo proveedor no tiene margen quedan sin margen y se listan para configurarlos.
- Un módulo nuevo, «Ajuste de márgenes», reúne proveedores, excepciones y pendientes.

## No objetivos

- No cambia cómo el cotizador, el validador, las listas, los apoyos y las liquidaciones **usan** el
  margen: siguen leyendo los mismos campos del producto.
- No cambia la regla de qué lista usa cada cliente (`customer_margin_field`).
- No cambia el margen Empleado JDH ni el impuesto al licor.
- Salsamentarias no existe (se retiró el 2026-11-23): la columna del Excel se ignora.

## Reglas

**Canales.** Food Service (`margin_list`), Mayoristas (`margin_wholesale`), Masivo Food
(`margin_mass_food`) y Market Apartadó (`margin_market`).

**Margen del proveedor.** Un valor por canal y proveedor comercial (`commercial_supplier_code`).
Market sale solo del proveedor y no admite excepciones; sin valor, usa el de Food Service, como hoy.

**Excepciones.** Reemplazan el margen del proveedor en Food Service, Mayoristas y Masivo Food:

| Nivel | Qué lleva | Ejemplo |
| --- | --- | --- |
| Referencia | proveedor + SKU + canal | Team: Crema Culinaria Mestre 17 % |
| Proveedor | proveedor + grupo, subcategoría o categoría + canal | Nestlé: subcategoría Parque de máquinas 14 % |
| General | grupo, subcategoría o categoría + canal | grupo Dispensadores |

El canal es uno de los tres o «Todos».

**Prioridad** (gana la primera que aplica, por canal):

1. Referencia.
2. Del proveedor: grupo, luego subcategoría, luego categoría.
3. General: grupo, luego subcategoría, luego categoría.
4. Margen del proveedor.

En cada paso, la regla del canal específico le gana a la de «Todos». Ejemplo Juniper: grupo Sirope
28 % en Todos y 22 % en Mayoristas → Food 28 %, Masivo Food 28 %, Mayoristas 22 %.

**Sin proveedor configurado.** Si el proveedor del producto no tiene margen, el producto queda sin
margen en los cuatro canales (las excepciones solas no bastan) y aparece en «Sin configurar».
Hoy son 96 productos activos de 1259 KIVE ANDINA y 539 JUAN D. HOYOS DISTRIBUCIONES.

**Productos con margen distinto hoy.** Se aplica la regla nueva: 1.239 productos cambian de margen
(Newell 383, ACO Unilever 287, Estra 212, Virutex 168…). Se entrega a BI el listado antes y
después para crear las excepciones que falten.

## Cómo se construye

**Enfoques considerados.**

- *Materializar (elegido):* un motor calcula el margen final y lo escribe en los campos del
  producto que ya leen todos los módulos. Ninguno de ellos cambia y todos ven el mismo valor.
- *Resolver al leer:* cada módulo aplicaría la regla. Toca 16 archivos y arriesga cálculos
  distintos entre módulos.

**Datos (API).**

- `supplier_margins`: código del proveedor comercial, los cuatro márgenes, observación, quién y
  cuándo.
- `margin_exceptions`: proveedor (opcional), tipo (`sku`, `grupo`, `subcategoria`, `categoria`),
  valor, canal (`food`, `mayoristas`, `masivo_food` o vacío = Todos), margen, observación,
  activa, quién y cuándo. Una referencia exige proveedor. No se repite la misma combinación.
- En `products`: `margin_rules` (JSON) con la regla que dio el margen de cada canal, para mostrar
  el origen («Proveedor», «Excepción: grupo Dispensadores»…).

**Motor.** Función pura `resolve(product, supplier_margin, exceptions) -> márgenes y origen por
canal`. El recálculo lee todos los productos, resuelve y escribe solo los que cambian
(`margin_source = "regla"`). Corre al final de la sincronización de productos (solo con `apply`)
y tras cada cambio en el módulo; devuelve cuántos productos cambiaron.

**Carga del maestro de proveedores.** Plantilla Excel con vista previa y aplicar, que también lee
la hoja «Margen Proveedor» tal como viene (`"1 - 3M COLOMBIA S.A."`, márgenes en fracción o en
puntos). Un código repetido con márgenes distintos se marca en la vista previa y se toma la
primera fila (así el 443 queda con Market 18 %). Además, edición en línea por proveedor.

**Maestro de productos.** Los márgenes por canal quedan de solo lectura, con su origen. Sale la
plantilla de márgenes y la edición a mano de esos campos. La plantilla queda solo con el impuesto
al licor, y el margen Empleado JDH sigue editable.

**Permisos.** Módulo `ajuste-margenes`, encendido por defecto en BI: `read` ve, `manage` cambia
proveedores y excepciones. Se sigue la skill `modulo-con-permisos`.

**UI (sesión de UI).** Módulo «Ajuste de márgenes» con tres pestañas: Proveedores (tabla editable,
plantilla y carga), Excepciones (lista con filtros y formulario) y Sin configurar (proveedores con
productos activos y sin margen, con su conteo). El grupo del menú «Solicitudes y costos», donde
están «Ajuste de criterios» y «Excepciones de margen», pasa a llamarse «Márgenes y criterios».

**Documentación.** `docs/reglas` (márgenes por producto) y el documento del módulo.

## Puesta en marcha

1. Cargar la hoja «Margen Proveedor» del Excel por la plantilla.
2. Precargar, para revisión de BI, las excepciones claras de la columna Observación:
   - Familia (233): grupo Dispensadores 10 %, Todos.
   - Fedco (234) y Altipal (31): categoría Aseo 20 %, Todos.
   - McCain (1002): categoría Aseo 20 %, Todos.
   - Nestlé (396): subcategoría Parque de máquinas 14 %, Todos.
   - Brinsa (70): categoría Aseo 20 %; categoría Alimentos 18 % en Food y Mayoristas.
   - Team (8): Crema Culinaria Mestre 17 %; Aceite Mestre Olivado Profesional y Aceite Oliva
     Extra Virgen 18 % (por SKU).
   - Juniper (930): grupos Sirope y Cocktails 28 % Todos, 22 % Mayoristas.
   - Ramo (435): Pasabocas 20 %, Ponqués 17 %.

   No se precargan los rangos («Proteína 15 % a 17 % en casos puntuales») ni el margen mínimo de
   RPB, que no es un margen óptimo.
3. Recalcular y entregar el listado de productos que cambian de margen.

## Decisiones mías (para revisar)

- El canal es opcional también en las excepciones por referencia («Todos»).
- Market sin margen de proveedor usa el de Food Service, como hoy.
- Nombre del grupo del menú: «Márgenes y criterios».
- La plantilla de impuesto al licor sigue en el maestro de productos.
