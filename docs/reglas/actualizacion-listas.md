---
titulo: Actualización de listas
resumen: Cómo se actualiza una lista de precios de SIESA completa: qué lista se abre, de qué clientes salen el margen, los apoyos y la última venta, cómo se valida y qué llevan los archivos de carga.
modulos: [actualizacion-listas]
orden: 48
---

Actualización de listas toma una lista de precios vigente de SIESA, la compara con el costo de
hoy y genera los archivos para cargar los precios nuevos en esa misma lista. Usa el motor del
[Cotizador](cotizador.md): el costo, el margen objetivo y los precios mínimo y óptimo están en
[Costos y márgenes](costos-y-margenes.md), y los apoyos en
[Apoyos de proveedores](apoyos-proveedores.md). Las listas principales no se actualizan aquí: van
por [Listas principales](listas-principales.md).

## Qué listas se actualizan aquí {#actualizacion-listas-permitidas}

- **Qué hace:** abre la actualización de cualquier lista de SIESA que no sea principal, elegida
  por su código o nombre, o desde un cliente (la lista que SIESA le tiene asignada).
- **Dónde aplica:** Actualización de listas › nueva actualización.
- **Excepciones:**
  - Las listas principales (1, 001, 002, 003, 004, 005, 009, 1M, 10T, 10U, 11N, 10N, 1DR y 35P,
    fijadas en la configuración del servidor) solo se actualizan en Listas principales.
  - Desde un cliente, la lista es la más frecuente entre sus sucursales activas. Un cliente sin
    lista asignada no se puede usar.
  - La lista se busca por código exacto (sin importar mayúsculas) o por parte del nombre (sin
    tildes); salen hasta 50.
- **Desde:** Sin fecha registrada.

## Líneas de la actualización {#actualizacion-lineas}

- **Qué hace:** cada referencia con precio vigente en la lista es una línea. La línea se compara
  contra el **precio actual de la lista**, no contra la última venta: con él se calculan el margen
  actual, la variación y la alerta bajo objetivo.
- **Dónde aplica:** Actualización de listas › líneas (columna «Precio actual»).
- **Cálculo:**
  ```formula
  precio actual = precio vigente de la lista por unidad de inventario
  variación = precio nuevo / precio actual − 1
  ```
- **Excepciones:**
  - De cada referencia se toma la fila de la unidad de inventario.
  - Se pueden agregar referencias que la lista no tiene; se calculan igual, sin precio actual, y
    se conservan al refrescar.
  - Un refresco vuelve a leer la lista como está hoy en SIESA y conserva los precios nuevos, las
    referencias agregadas y el C.O. elegido a mano.
  - Máximo 10.000 referencias por actualización.
- **Desde:** Sin fecha registrada.

## Precio marcador {#actualizacion-precio-marcador}

- **Qué hace:** un precio de $1 o menos en la lista es un marcador de SIESA, no un precio. La
  línea queda sin precio actual y con el aviso «La lista tiene un precio marcador».
- **Dónde aplica:** Actualización de listas › líneas (alerta de precio marcador).
- **Excepciones:** sin precio actual no hay margen actual, variación ni alerta bajo objetivo; el
  precio mínimo y el óptimo sí se calculan.
- **Ejemplo:** unas 100 referencias de la lista 1 y la lista promocional PRM traen precios de $1.
- **Desde:** Sin fecha registrada.

## Clientes de la lista {#actualizacion-clientes-de-la-lista}

- **Qué hace:** junta todas las sucursales asignadas a la lista como si fueran un cliente. El
  canal más frecuente da el margen objetivo y los C.O. que facturan dan el costo. La
  actualización no tiene vendedor.
- **Dónde aplica:** Actualización de listas › cabecera (C.O., margen y avisos) y líneas.
- **Excepciones:**
  - El margen objetivo sale de la familia de la lista cuando la tiene (ver
    [Costos y márgenes](costos-y-margenes.md#margen-objetivo-de-lista)).
  - Un C.O. de la Costa (004) entre las sucursales gana; con varios C.O. y una lista sin bodegas
    propias, el costo es Nacional. El C.O. se puede cambiar a mano y el refresco lo conserva.
  - Avisos: «lista compartida» (más de un NIT activo), «La lista no tiene clientes activos» (se
    usa el margen Food Service y el costo Nacional) y «La lista no tiene precios vigentes».
  - Un vendedor o un coordinador solo encuentra las listas de sus propias sucursales. En una
    lista de 2 a 50 clientes, el contexto, los apoyos y las últimas ventas salen solo de sus
    sucursales. Una lista de más de 50 clientes solo la actualizan BI y los directores. Las
    sucursales de un vendedor asignado cuentan como propias mientras dure la delegación (ver
    [Delegación de clientes](delegacion-clientes.md#delegacion-alcance)).
  - Si las sucursales del vendedor de un cliente tienen varias listas, elige cuál actualizar.
  - Al refrescar, validar o releer ventas se usa siempre la cartera de quien creó la
    actualización.
- **Desde:** Sin fecha registrada. La cartera por sucursal rige desde el 2026-12-04.

## Última venta por lista {#actualizacion-ultima-venta}

- **Qué hace:** muestra, solo para informar, la última venta de cada referencia a los clientes de
  la lista en los últimos 12 meses: su fecha, documento, precio y costo unitario. No mueve costo,
  margen, precios sugeridos ni conteos.
- **Dónde aplica:** Actualización de listas › líneas (tooltip «Última venta») y detalle del ítem.
- **Cálculo:**
  ```formula
  precio de la última venta = subtotal / cantidad
  costo de la última venta = costo de la línea / cantidad
  última venta = la más reciente por fecha; en empate, el documento de número mayor
  ```
- **Excepciones:**
  - Solo ventas, no devoluciones, con cantidad y subtotal mayores que cero. Un costo de 0 o menos
    no se muestra.
  - Creada desde un cliente: las ventas a ese cliente en sus sucursales de la lista. Creada por
    lista: las ventas a las sucursales activas de la lista.
  - Una lista con más de 1.000 sucursales activas toma la última venta de toda la compañía.
  - Si el DWH no responde a tiempo, la actualización se crea igual con el aviso «El
    datawarehouse no respondió a tiempo con la última venta», y se vuelve a leer sola en segundo
    plano (a los 15, 30, 60, 120 y 240 segundos). Un refresco conserva la última venta que ya
    tenía cada línea.
- **Desde:** Sin fecha registrada. La relectura en segundo plano rige desde el 2026-11-20.

## Apoyos de la lista {#actualizacion-apoyos}

- **Qué hace:** cuentan los apoyos de todos los clientes activos de la lista. Cada uno se muestra
  con su precio mínimo y su precio óptimo, y se aplica el que deja el precio mínimo más bajo (ver
  [Apoyos de proveedores](apoyos-proveedores.md#apoyo-prioridad)).
- **Dónde aplica:** Actualización de listas › detalle del ítem (apoyos con su mínimo y su óptimo)
  y apoyo aplicado.
- **Excepciones:**
  - Un apoyo cubre la lista si cubre al menos a uno de sus clientes activos. Uno de un cliente
    solo cuenta si ese cliente está en la lista; uno de un grupo empresarial, si algún cliente de
    la lista es del grupo. Los demás se revisan contra cada combinación de canal, unidad de
    negocio y regional de los clientes.
  - Los apoyos en revisión, de una sola bodega, los rebates y los que no se pueden calcular se
    listan con el motivo y no se aplican.
  - Un Precio mínimo autorizado JDH deja como precio mínimo el precio autorizado y como óptimo el
    de lista (ver [Apoyos de proveedores](apoyos-proveedores.md#apoyo-precio-minimo-autorizado)).
  - La excepción de margen por categoría no aplica aquí: es de un solo cliente.
- **Desde:** Sin fecha registrada. Los apoyos de grupo empresarial se muestran desde el
  2026-11-20; el Precio mínimo autorizado, desde el 2026-12-16.

## Validación de la lista completa {#actualizacion-flujo-validacion}

- **Qué hace:** la actualización se envía a validación entera, como una cotización: quien edita
  pone los precios nuevos, la envía, BI la valida, descarga los archivos y la marca cargada. No
  hay revisión ítem por ítem.
- **Dónde aplica:** Actualización de listas › «Continuar proceso», panel de validación y «Por
  cargar».
- **Cálculo:**
  ```formula
  borrador → pendiente de validación → pendiente de carga → cargada
  pendiente de validación → borrador   (BI la devuelve con un motivo, o quien la creó la retira)
  ```
- **Excepciones:**
  - Enviarla exige al menos una referencia activa con precio nuevo, con unidad y en pesos
    enteros. Las líneas bajo el mínimo, sin objetivo o sin costo pasan marcadas y no bloquean.
  - Pendiente de validación no se edita.
  - Pendiente de carga o cargada está cerrada: no cambia ni con un refresco. Para volver a
    actualizar la lista se crea una nueva.
  - Validan, descargan los archivos y marcan cargada quienes gestionan Actualización de listas en
    BI y los administradores. Quien solo tiene lectura ve sus propias actualizaciones.
  - Los ítems validados uno por uno antes del 2026-11-19 siguen en «Por cargar» hasta que se
    carguen; no entran ítems nuevos.
  - Al enviarla a validación, BI recibe una notificación en la campana de la plataforma
    («Actualización de lista por validar») que abre la actualización. Las Listas principales no
    avisan: son de BI.
  - Al marcarla cargada, quien la creó recibe en su campana «Lista … cargada en SIESA», con las
    referencias y la fecha de vigencia. Si otra persona la envió a validación, también le llega.
    Quien la cargó no recibe su propio aviso.
- **Desde:** 2026-11-19. Decisión de BI: la actualización se valida completa; la revisión por
  ítem queda solo en Listas principales. La notificación a BI rige desde el 2026-12-18 y la de
  lista cargada desde el 2026-12-23.

## Actualización de lista de precios para los clientes {#actualizacion-aviso-clientes}

- **Qué hace:** genera el documento «Actualización de lista de precios» (Excel y PDF) para
  avisar a los clientes de la lista qué referencias cambian de precio y cuáles lo mantienen. No
  lleva costos ni márgenes.
- **Dónde aplica:** Actualización de listas › descargas de la actualización.
- **Cálculo:**
  ```formula
  precio anterior = el de la lista cuando se armó la actualización
  precio nuevo = el de la actualización; si no tiene, el anterior
  Cambia = el precio nuevo es distinto del anterior; Nueva = la lista no tenía precio; si no, Se mantiene
  variación = precio nuevo / precio anterior − 1
  ```
- **Excepciones:**
  - Primero van las que cambian, luego las nuevas y luego las que se mantienen.
  - Una referencia inactiva, un producto solo para cotización o una sin ningún precio (un precio
    marcador de $1 sin precio nuevo) no salen.
  - Se descarga en cualquier estado y sigue disponible después de marcarla cargada.
- **Desde:** 2026-12-18.

## Siempre actualiza la misma lista {#actualizacion-sin-creacion}

- **Qué hace:** los archivos de una actualización escriben siempre en la misma lista que se
  abrió. Aquí no se crean listas nuevas.
- **Dónde aplica:** Actualización de listas › «Continuar proceso» y validación.
- **Excepciones:** crear una lista nueva solo se hace desde el Cotizador, con el código que da
  quien valida (ver [Cotizador](cotizador.md#cotizador-actualizacion-o-creacion)).
- **Desde:** Sin fecha registrada.

## Archivos de carga y fecha de activación {#actualizacion-archivos}

- **Qué hace:** al validar se liberan dos archivos para SIESA con los precios nuevos: el Excel
  ACTUALIZACION LISTAS PRECIOS (hojas Precios e Impuestos en valor) y el plano de importación
  (registro de precio y, debajo, el de impuesto en valor).
- **Dónde aplica:** Actualización de listas › «Por cargar» (descargar Excel y plano).
- **Excepciones:**
  - Solo van las referencias activas con precio nuevo mayor que cero. Una referencia inactiva o
    sin precio nuevo no se toca en SIESA.
  - El precio va por unidad de inventario, antes de IVA y en pesos enteros, con la unidad de
    SIESA.
  - El plano reemplaza el precio existente de la referencia en la lista. El registro de lista
    nueva solo sale en una creación del Cotizador.
  - La fecha de activación es mañana si no se da y nunca anterior a hoy. Si pasa mientras espera
    la validación, al validar queda la del día; si pasa mientras espera la carga, los archivos
    salen con la fecha de hoy. Una ya cargada descarga con la fecha con que se cargó.
  - Al validar, quien valida puede cambiar la fecha de activación por hoy o un día posterior
    (desde el 2026-12-16).
  - El plano es texto ASCII: una descripción o referencia con tildes o más larga que su campo no
    se puede escribir.
- **Desde:** Sin fecha registrada. La fecha de activación vencida se corrige desde el 2026-11-20.

## Un solo archivo para varias listas {#actualizacion-archivo-combinado}

- **Qué hace:** cuando hay varias listas validadas por cargar, se descarga un solo Excel o un solo
  plano con todas las que se elijan y se marcan cargadas juntas. Cada una se puede seguir
  descargando y marcando por separado.
- **Dónde aplica:** Actualización de listas › «Por cargar» (actualizaciones y cotizaciones
  validadas).
- **Excepciones:**
  - Cada lista conserva la fecha de activación con que se validó; si ya pasó, sale la de hoy.
  - Si una referencia está en dos actualizaciones de la misma lista con la misma fecha, va el
    precio que se validó de último. Con fechas distintas van los dos precios.
  - Se marcan todas o ninguna: si una cambió o alguien ya la marcó, hay que recargar y descargar
    el archivo de nuevo.
  - El Excel no crea listas nuevas en SIESA. Si el archivo lleva una creación, se carga el plano.
  - Máximo 200 listas por archivo.
- **Desde:** 2026-12-23.

## Impuesto al licor en los archivos {#actualizacion-impuesto-licor}

- **Qué hace:** a cada referencia con impuesto al consumo de licores le escribe, junto al precio,
  su valor por unidad en la hoja Impuestos en valor y en el plano, con la llave 0011
  (importados) o 0024 (nacionales).
- **Dónde aplica:** Actualización de listas › archivos de carga; líneas (impuesto y precio con
  impuesto).
- **Cálculo:**
  ```formula
  valor del impuesto = el que SIESA tiene hoy en la lista, por unidad de inventario; si no lo tiene, el del maestro de márgenes según la regional
  regional = Costa si alguno de los C.O. del costo es el 004; si no, Nacional
  ```
- **Excepciones:**
  - Una referencia sin llave de impuesto al licor, o con valor 0, no lleva registro de impuesto.
  - El cambio masivo del impuesto al licor en todas las listas es otro proceso (ver
    [Listas principales](listas-principales.md#licor-cambio-masivo)).
- **Desde:** Sin fecha registrada.

## Quitar referencias con la plantilla {#actualizacion-plantilla-quitar}

- **Qué hace:** en una lista grande, permite descargar las líneas en Excel, borrar las filas de
  las referencias que no deben ir y subir el archivo para quitarlas de la actualización.
- **Dónde aplica:** Actualización de listas › descargar y subir plantilla.
- **Excepciones:**
  - Solo cuenta la columna Referencia; los precios y demás columnas no se leen.
  - Primero muestra qué se quitaría, qué referencias del archivo no están en la actualización y
    cuántas quedan; después aplica.
  - Se rechaza un archivo de otra lista, sin referencias o que no deja ninguna.
  - Las quitadas no vuelven con un refresco; agregarlas de nuevo las recupera.
  - En SIESA su precio no cambia: no van en los archivos, pero tampoco se borran de la lista.
  - Máximo 10 MB y 20.000 filas.
- **Desde:** 2026-11-25.
