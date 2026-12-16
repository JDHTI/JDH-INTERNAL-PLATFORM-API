---
titulo: Maestro de vendedores
resumen: Equipo, clase, regional, unidad de negocio y coordinador de cada vendedor; cómo se diligencia la plantilla, qué valida la plataforma antes de cargarla al DWH y qué reglas dependen de él.
modulos: [maestro-vendedores]
orden: 95
---

El maestro de vendedores dice a qué equipo, regional y unidad de negocio pertenece cada vendedor, y
quién coordina cada equipo. La fuente de verdad es el Excel «Maestro Vendedores JDH»: BI lo
diligencia en la plataforma y la plataforma lo envía al DWH, que lo guarda y lo publica. El
Presupuesto comercial, el Cotizador, el Validador de pedidos y el Maestro de apoyos leen de ahí el
equipo de cada vendedor (ver [Presupuesto comercial](presupuesto-comercial.md) y
[Costos y márgenes](costos-y-margenes.md)).

## Qué guarda el maestro {#vendedores-que-guarda}

- **Qué hace:** por cada vendedor del ERP guarda su equipo, la clase del equipo, la regional y la
  unidad de negocio; por cada coordinador, el equipo que coordina, y la lista de directores. La
  plataforma no guarda el archivo, porque trae datos personales (documentos, correos, celulares):
  solo registra quién lo cargó, cuándo, el nombre y tamaño del archivo y lo que respondió el DWH.
- **Dónde aplica:** Maestro de vendedores › plantilla, simulación, carga e historial de cargas.
- **Excepciones:**
  - Quien tiene lectura descarga la plantilla, simula un archivo y ve el historial de cargas;
    solo quien gestiona carga el archivo y administra los equipos. El módulo está encendido por
    defecto en BI.
  - Los vendedores que no vienen en el archivo no cambian: conservan su equipo, regional y unidad.
- **Desde:** 2026-11-26. La carga pasó de la plataforma de proveedores a esta plataforma.

## Plantilla del maestro {#vendedores-plantilla}

- **Qué hace:** entrega el Excel con tres hojas (COMERCIALES JDH, Coordinadores y Directores), el
  encabezado en la fila 1 y todas las columnas como texto, para que un documento no pierda los
  ceros a la izquierda. Viene llena con el maestro de hoy, así que BI solo cambia las
  reasignaciones del mes y sube la plantilla completa.
- **Dónde aplica:** Maestro de vendedores › descargar plantilla (llena o vacía).
- **Excepciones:**
  - Trae los vendedores activos que ya tienen equipo o unidad de negocio, con su documento,
    equipo, regional, unidad, coordinador del equipo, correo, celular y centro de costo; más los
    coordinadores y los directores.
  - EQUIPO es una lista cerrada: Excel no deja escribir un equipo que no esté en el maestro de
    equipos. CLASE se llena sola con la clase del equipo.
  - REGIONAL (y C.O en Coordinadores) y UNIDAD NEGOCIO traen lista, pero solo avisan: un valor
    fuera de la lista se puede guardar, con las consecuencias de
    [Regional del vendedor](maestro-vendedores.md#vendedores-regional) y
    [Unidad de negocio](maestro-vendedores.md#vendedores-unidad-negocio).
  - Regionales de la lista: ACO URABA, ANTIOQUIA, BOGOTA, CARTAGENA, CENTRO, COSTA, OCCIDENTE,
    ORIENTE, URABA, VALLEDUPAR y VARIOS.
- **Desde:** Sin fecha registrada. La lista cerrada de equipos rige desde 2026-11-27.

## Cómo se identifica a cada vendedor {#vendedores-identificacion}

- **Qué hace:** cada fila de COMERCIALES JDH se cruza con el vendedor del ERP por su N° DOCUMENTO
  (la cédula o el NIT del vendedor). La fila que no se puede cruzar se rechaza y las demás siguen.
- **Dónde aplica:** Maestro de vendedores › simulación y carga.
- **Excepciones:**
  - Documento vacío: fila rechazada («DOCUMENTO vacío»).
  - Documento que no es de ningún vendedor del ERP, o que es de varios: fila rechazada.
  - Si el documento no aparece tal cual, se prueba con otros ceros a la izquierda (Excel guarda
    «0314» como 314). Si así se encuentra, la fila pasa con un aviso.
  - Un vendedor que viene dos veces: gana la última fila, con un aviso.
  - Sin la hoja COMERCIALES JDH, Coordinadores o Directores, sin la columna del documento (o sin
    UNIDAD NEGOCIO en COMERCIALES JDH), o con encabezados repetidos, se rechaza el archivo
    completo.
- **Desde:** 2026-11-26.

## Equipo y clase del vendedor {#vendedores-equipo-y-clase}

- **Qué hace:** el equipo de cada vendedor debe estar en el maestro de equipos, y su clase es
  siempre la del maestro, nunca la que diga el archivo. Antes de enviar el archivo al DWH, la
  plataforma escribe en la columna CLASE de cada fila la clase del equipo en el maestro.
- **Dónde aplica:** Maestro de vendedores › simulación y carga.
- **Excepciones:**
  - Una fila (de vendedor o de coordinador) con un equipo fuera del maestro se rechaza en la
    simulación, y la carga se niega completa mientras exista una sola. El equipo nuevo se crea
    primero en Equipos y se vuelve a descargar la plantilla.
  - Un vendedor sin EQUIPO queda sin equipo, con un aviso.
  - Los equipos ocultos no se pueden usar.
- **Desde:** 2026-11-27. Decisión de BI: los equipos salen del maestro de equipos, para no crear
  nombres nuevos por un error de escritura.

## Maestro de equipos {#vendedores-maestro-equipos}

- **Qué hace:** reúne los equipos que publica el DWH y los creados en la plataforma, cada uno con
  su clase y cuántos vendedores activos tiene. Quien gestiona crea un equipo (nombre y clase
  obligatorios), cambia su clase o lo oculta de la plantilla.
- **Dónde aplica:** Maestro de vendedores › Equipos.
- **Excepciones:**
  - Nombres y clases se guardan en mayúsculas y con espacios simples. Un nombre que ya existe no
    se puede volver a crear.
  - Cuando la plataforma tiene permiso de escritura en el DWH, el equipo nuevo o el cambio de
    clase quedan en el DWH de inmediato. Sin ese permiso, esperan en la plataforma hasta la
    siguiente carga del maestro.
  - Ocultar un equipo solo lo saca de la plantilla. Un equipo nunca se borra ni se renombra en el
    DWH, porque dejaría a sus vendedores sin equipo.
- **Desde:** 2026-11-27.

## Regional del vendedor {#vendedores-regional}

- **Qué hace:** traduce la REGIONAL del archivo a la regional que guarda el DWH. Si es el nombre
  de un centro de operación, toma la regional de ese C.O. (ACO URABA es URABA); si no, se usa como
  nombre de regional.
- **Dónde aplica:** Maestro de vendedores › simulación y carga; Presupuesto comercial › grupos y
  filtros por regional.
- **Excepciones:**
  - Vacía, VARIOS o NACIONAL: queda en VARIOS.
  - Un nombre que no es ni un C.O. ni una regional del ERP queda en VARIOS, con un aviso.
- **Desde:** 2026-11-26.

## Unidad de negocio {#vendedores-unidad-negocio}

- **Qué hace:** guarda la UNIDAD NEGOCIO de cada vendedor en mayúsculas y sin tildes. Es texto
  libre: un nombre que no existe crea una unidad de negocio nueva.
- **Dónde aplica:** Maestro de vendedores › simulación y carga; Presupuesto comercial › grupos y
  filtros por unidad.
- **Excepciones:**
  - MIX FOOD-MASIVO se guarda como FOOD SERVICE / MASIVO y MIX RETAIL-MASIVO como RETAIL /
    MASIVO. La barra siempre queda con un espacio a cada lado.
  - Unidades de la lista de la plantilla: FOOD SERVICE, FOOD SERVICE / MASIVO, FOOD SERVICE /
    MASIVO FOOD, MARKET, MASIVO, RETAIL, RETAIL / MASIVO y VARIOS.
  - La unidad de negocio no decide el margen objetivo: eso lo hace la clase del equipo (ver
    [Qué reglas dependen del maestro](maestro-vendedores.md#vendedores-efecto-en-otras-reglas)).
- **Desde:** 2026-11-26.

## Coordinadores y directores {#vendedores-coordinadores}

- **Qué hace:** la hoja Coordinadores dice qué equipos coordina cada persona. Los equipos de un
  coordinador dan su alcance: ve los clientes de los vendedores activos de esos equipos.
- **Dónde aplica:** Maestro de vendedores › simulación y carga; Cotizador y Presupuesto comercial
  › clientes y vendedores que ve un coordinador.
- **Excepciones:**
  - EQUIPO puede traer varios equipos separados por coma o punto y coma («JUNIOR MEDELLIN, CALL
    CENTER MEDELLIN»). La barra no separa: «JUNIOR/CALL MEDELLIN» es el nombre de un equipo. Si
    la hoja Directores trae EQUIPO, se lee igual.
  - Cada equipo debe estar en el maestro de equipos. Uno que no está se rechaza en la simulación,
    con el nombre parecido si lo hay («CALL MEDELLIN» → ¿CALL CENTER MEDELLIN?).
  - Cada equipo de un coordinador solo se enlaza si algún vendedor del archivo tiene ese mismo
    equipo; si no, conserva el que tenía, y la simulación lo avisa.
  - Un coordinador sin EQUIPO se avisa en la simulación.
  - Mientras el DWH no publique los varios equipos por persona (vista
    `consumo.supervisor_equipos`), el alcance usa el único equipo de cada coordinador.
  - COORDINADOR y DIRECTOR de la hoja de vendedores se cruzan por nombre con las hojas
    Coordinadores o Directores. Un nombre que no está en ninguna se avisa; N/A, NA, NINGUNO, NO
    APLICA y «-» se ignoran.
  - Un director sin equipo no coordina: lo que ve sale de su permiso de director comercial.
  - El equipo del coordinador sale de este maestro, nunca del supervisor que trae SIESA.
- **Desde:** 2026-11-24 para el alcance del coordinador desde el maestro comercial. Varios equipos
  por persona, desde el 2026-12-16.

## Simulación antes de cargar {#vendedores-simulacion}

- **Qué hace:** lee el archivo con las mismas reglas de la carga y lo compara con lo que el DWH
  publica hoy, sin escribir nada. La carga del DWH no tiene simulación propia: todo lo que se sube
  se escribe.
- **Dónde aplica:** Maestro de vendedores › simulación.
- **Excepciones:** el resultado muestra:
  - vendedores leídos, cruzados, sin cambios y con cambios, con el antes y el después de equipo,
    clase, regional y unidad de negocio;
  - filas rechazadas y avisos, con hoja y fila;
  - equipos nuevos, equipos que quedan vacíos y vendedores activos por equipo antes y después;
  - vendedores activos con ventas en el mes en curso o el anterior que el archivo deja por fuera
    (conservan su asignación), de más a menos líneas de venta;
  - coordinadores cuyo equipo no se enlaza a ningún vendedor del archivo.
- **Desde:** 2026-11-26.

## Carga al DWH {#vendedores-carga}

- **Qué hace:** envía el archivo al DWH, que resuelve cada fila contra el ERP, actualiza a cada
  vendedor que viene en él y publica el maestro. La plataforma devuelve la respuesta del DWH tal
  cual: conteos, filas rechazadas y avisos.
- **Dónde aplica:** Maestro de vendedores › cargar.
- **Excepciones:**
  - Solo un archivo .xlsx de hasta 10 MB (configuración del servidor; la cambia TI).
  - La carga se niega si alguna fila tiene un equipo fuera del maestro de equipos (ver
    [Equipo y clase del vendedor](maestro-vendedores.md#vendedores-equipo-y-clase)).
  - Si el DWH rechaza el archivo, se muestra su motivo; si no responde, la carga queda como error.
    En los dos casos queda en el historial.
  - La carga escribe directamente en el DWH; se recomienda simular antes.
- **Desde:** 2026-11-26.

## Qué reglas dependen del maestro {#vendedores-efecto-en-otras-reglas}

- **Qué hace:** el equipo, su clase, la regional y la unidad de negocio de cada vendedor alimentan
  otras reglas de BI.
- **Dónde aplica:** Presupuesto comercial › tablero; Cotizador, Validador de pedidos y Maestro de
  apoyos › margen objetivo del cliente; Cotizador › clientes de un coordinador.
- **Excepciones:**
  - **Margen Masivo Food:** un cliente cuyo vendedor actual está en un equipo de clase MASIVO
    FOOD usa el margen Masivo Food, salvo que facture desde el C.O. 200 o sea del canal
    Mayoristas y distribuidores o Subdistribuidor, que usan Market Apartadó y Mayoristas. Lo que
    cuenta es la clase del equipo, no la unidad de negocio. El orden completo está en
    [Costos y márgenes](costos-y-margenes.md#margen-objetivo-por-canal).
  - **Presupuesto comercial:** las filas se agrupan por la regional, la unidad de negocio y el
    equipo de cada vendedor, y aparecen todos los vendedores activos con unidad de negocio (ver
    [Presupuesto comercial](presupuesto-comercial.md#presupuesto-vendedor-actual)).
  - **Coordinadores:** ven los clientes de los vendedores activos de su equipo.
  - Las copias de la plataforma se refrescan solas: el equipo y la clase del vendedor de cada
    cliente, todos los días después de la carga de identidad del DWH (hacia las 03:42); el
    maestro del Presupuesto comercial, de lunes a sábado después de la carga de ventas. Para no
    esperar, Actualización de maestros › Clientes también vuelve a copiar los clientes.
- **Desde:** 2026-12-14 para el orden actual del margen Masivo Food (antes la clase MASIVO FOOD
  ganaba sobre el canal Mayoristas). El margen por clase de equipo rige desde 2026-11-17.
