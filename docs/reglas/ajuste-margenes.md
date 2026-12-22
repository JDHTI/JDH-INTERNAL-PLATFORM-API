---
titulo: Ajuste de márgenes
resumen: De dónde sale el margen óptimo de cada producto (el margen de su proveedor por canal, corregido por excepciones por referencia, grupo, subcategoría o categoría), en qué orden se aplican las reglas y cuándo se recalcula.
modulos: [ajuste-margenes]
orden: 85
---

El margen óptimo de cada producto ya no se carga referencia por referencia. Sale del margen de su
proveedor comercial en cada canal y de las excepciones que BI define. La plataforma lo calcula y
lo guarda en el producto, y de ahí lo toman el Cotizador, Actualización de listas, Listas
principales, el Validador de pedidos, el Maestro de apoyos y la Liquidación de apoyos (ver
[Márgenes del producto](maestros.md#maestros-margenes-producto)).

## Margen por proveedor {#ajuste-margen-proveedor}

- **Qué hace:** cada proveedor comercial tiene un margen óptimo por canal: Food Service (Lista 1),
  Mayoristas, Masivo Food y Market Apartadó. Todo producto de ese proveedor toma esos márgenes,
  salvo que una excepción lo cambie.
- **Dónde aplica:** Ajuste de márgenes › Proveedores (tabla editable, plantilla y carga).
- **Excepciones:**
  - El proveedor es el del maestro de productos (código del proveedor comercial).
  - Un canal vacío deja ese margen vacío en sus productos; Masivo Food toma después el de Food
    Service, como antes (ver [Márgenes del producto](maestros.md#maestros-margenes-producto)).
  - Market Apartadó solo sale del proveedor: ninguna excepción lo cambia. Sin valor propio toma el
    Food Service del proveedor, no el de una excepción.
  - Un proveedor con los cuatro márgenes vacíos no cuenta como configurado: se quita y sus
    productos pasan a «Sin configurar». En la plantilla, una fila vacía no se carga.
  - La plantilla tiene la forma de la hoja «Margen Proveedor» del libro Maestro Margen, así que el
    libro del área se sube tal cual. Se simula primero y solo al aplicar se escribe. La columna
    Margen Salsamentarias se ignora.
  - Un código de proveedor repetido con márgenes distintos toma la primera fila y se avisa. Un
    código que no está en el maestro comercial se reporta y no se carga.
- **Ejemplo:** 3M (código 1) con Food 20 %, Mayoristas 13 %, Masivo Food 20 % y Market 20 %: todos
  sus productos quedan con esos márgenes.
- **Desde:** 2026-12-17. Antes cada producto tenía sus márgenes cargados a mano por archivo.

## Excepciones de margen por producto {#ajuste-excepciones}

- **Qué hace:** reemplaza el margen del proveedor en Food Service, Mayoristas o Masivo Food para
  una referencia, un grupo, una subcategoría o una categoría.
- **Dónde aplica:** Ajuste de márgenes › Excepciones.
- **Excepciones:**
  - Hay tres niveles: por referencia (proveedor + referencia), del proveedor (proveedor + grupo,
    subcategoría o categoría) y general (grupo, subcategoría o categoría de cualquier proveedor).
  - Cada excepción es para un canal o para «Todos» (Food Service, Mayoristas y Masivo Food).
  - El grupo, la subcategoría y la categoría se comparan sin tildes ni mayúsculas. La excepción
    se rechaza si ningún producto la cumple, o si la referencia no es de ese proveedor.
  - No puede haber dos excepciones activas con el mismo proveedor, tipo, valor y canal.
  - **Varias referencias a la vez** (desde el 2026-12-22): el mismo canal y margen se aplican a una
    lista de referencias de un proveedor, hasta 1.000. Cada referencia queda como una excepción
    aparte. Si ya tenía una para ese canal, se actualiza con el margen nuevo. Las que no están en
    el maestro o son de otro proveedor quedan por fuera, con su motivo.
  - Quitar una excepción la deja en el historial; sus productos vuelven a la siguiente regla.
- **Ejemplo:** Juniper (930) con el grupo Sirope al 28 % en Todos y al 22 % en Mayoristas: sus
  siropes quedan con Food 28 %, Masivo Food 28 % y Mayoristas 22 %.
- **Desde:** 2026-12-17.

## Qué regla gana {#ajuste-prioridad}

- **Qué hace:** cuando a un producto le aplican varias reglas, gana la más específica.
- **Dónde aplica:** todo producto, en cada canal por separado.
- **Cálculo:**
  ```formula
  1. excepción por referencia
  2. excepción del proveedor: grupo → subcategoría → categoría
  3. excepción general: grupo → subcategoría → categoría
  4. margen del proveedor
  en cada paso, la del canal le gana a la de «Todos»
  ```
- **Excepciones:**
  - Si el proveedor del producto no tiene margen, el producto queda sin margen en los cuatro
    canales aunque una excepción lo cumpla: primero se configura el proveedor.
- **Ejemplo:** Familia tiene el grupo Dispensadores al 10 %, y hay una regla general de
  Dispensadores al 12 %: los dispensadores de Familia quedan en 10 % y los de otros proveedores en
  12 %.
- **Desde:** 2026-12-17. Decisión de BI: la regla más específica gana.

## Proveedores sin configurar {#ajuste-sin-configurar}

- **Qué hace:** lista los proveedores con productos activos que no tienen margen, con cuántos
  productos activos tiene cada uno. Esos productos no tienen margen hasta que se configure su
  proveedor.
- **Dónde aplica:** Ajuste de márgenes › Sin configurar.
- **Excepciones:**
  - Un producto sin proveedor en el maestro también sale aquí, sin código.
- **Desde:** 2026-12-17.

## Puesta en marcha de las reglas {#ajuste-activacion}

- **Qué hace:** mientras BI no active las reglas, ningún margen de producto se escribe: cada
  recálculo solo informa cuántos productos cambiarían. Así, al desplegar (sin proveedores cargados)
  los márgenes vigentes no se pierden.
- **Dónde aplica:** Ajuste de márgenes › Activar reglas.
- **Excepciones:**
  - El orden es: cargar la hoja «Margen Proveedor», revisar la simulación, activar. Al activar se
    recalculan todos los productos.
  - Los márgenes que había antes quedaron copiados al instalar el módulo, para comparar el antes y
    el después y para volver atrás si hiciera falta.
- **Desde:** 2026-12-17.

## Cuándo se recalcula {#ajuste-recalculo}

- **Qué hace:** recalcula el margen de todos los productos, activos e inactivos, y escribe solo
  los que cambian. Cada producto guarda qué regla le dio cada margen.
- **Dónde aplica:** al guardar un proveedor, al crear, cambiar o quitar una excepción, al cargar
  la plantilla y al terminar cada copia del maestro de productos desde el DWH.
- **Excepciones:**
  - Un producto nuevo, o uno al que el DWH le cambia el proveedor, el grupo o la categoría, toma
    su margen en la copia siguiente, sin que nadie lo cargue.
  - Una copia vacía del DWH no recalcula. Si el recálculo falla, la copia de productos no se da
    por fallida: el siguiente cambio o la siguiente copia recalculan.
  - Se hace un recálculo a la vez, aunque lo pidan la copia y una persona al mismo tiempo.
  - Cada cambio queda en el historial con quién y cuándo; un recálculo solo si cambió algo.
- **Desde:** 2026-12-17.

## Quién ve y quién cambia {#ajuste-permisos}

- **Qué hace:** el módulo Ajuste de márgenes está encendido por defecto en BI. Leer lo ve todo;
  gestionar cambia proveedores y excepciones.
- **Dónde aplica:** Ajuste de márgenes.
- **Desde:** 2026-12-17.
