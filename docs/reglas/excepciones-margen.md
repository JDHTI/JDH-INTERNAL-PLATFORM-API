---
titulo: Excepciones de margen y apoyos internos
resumen: Quién pide y quién aprueba una excepción de margen o un apoyo interno, sus estados, qué cambia en el apoyo, la cotización y el precio al aprobarse, su vigencia, los soportes y el seguimiento.
modulos: [solicitudes-apoyos, aprobacion-apoyos-internos]
orden: 30
---

Hay dos caminos para bajar el margen exigido con autorización:

- **Excepción margen mínimo autorizado JDH sobre un apoyo del maestro:** Comercial la pide sobre
  uno o varios apoyos existentes y BI la decide. Cambia el apoyo para todos los clientes que cubre.
- **Apoyo interno:** quien cotiza lo pide para un cliente y unas referencias, desde la cotización
  o desde el panel de solicitudes. Puede ser un margen autorizado JDH o una solicitud de margen
  proveedor (bajar el mínimo de un % Margen Garantizado). Aprobado, crea un apoyo nuevo solo para
  ese cliente.

Los dos tienen tres estados: **pendiente**, **aprobada** y **rechazada**. Qué hace una Excepción
margen JDH en los precios está en [Apoyos de proveedores](apoyos-proveedores.md).

## Pedir una excepción JDH sobre un apoyo {#excepcion-jdh-solicitud}

- **Qué hace:** Comercial pide a BI un margen mínimo autorizado JDH para uno o varios apoyos
  vigentes del maestro. La solicitud nace pendiente y no cambia el apoyo hasta que BI la apruebe.
- **Dónde aplica:** Excepciones de margen › solicitar desde el maestro de apoyos (selección de
  apoyos) y mis solicitudes.
- **Excepciones:**
  - Solo sobre un apoyo activo, encendido, sin observaciones de revisión y vigente hoy. Si el apoyo
    cambió desde que se abrió, la solicitud no se guarda y hay que recargar.
  - El margen pedido va de 0 % a menos de 100 %, con hasta seis decimales. No se compara con el
    margen actual del producto ni del apoyo.
  - El motivo es obligatorio, de 3 a 2.000 caracteres.
  - Una selección lleva de 1 a 100 apoyos del mismo proveedor y del mismo cliente: con NIT puede
    mezclar sucursales del NIT; sin NIT, deben coincidir grupo, nombre y sucursal. Cada apoyo
    queda con su propia solicitud, valor y motivo. Si uno falla, no se guarda ninguno.
  - Puede haber varias solicitudes pendientes sobre el mismo apoyo. La propuesta no se edita:
    otro valor es otra solicitud.
  - El margen aprobado vale para todo el alcance del apoyo. Para un solo cliente está el
    [apoyo interno](excepciones-margen.md#apoyo-interno-origen).
  - Pide quien gestiona Excepciones de margen en Comercial; quien la gestiona en BI y los
    administradores también pueden.
  - Las solicitudes anteriores a las reglas v2 pedían un % JDH o un costo pactado JDH. Las que
    sigan pendientes se pueden decidir, pero ya no se crean.
- **Desde:** Sin fecha registrada. Desde las reglas v2 de BI (2026-11-17) toda solicitud nueva pide
  el margen mínimo autorizado JDH. El módulo se llama Excepciones de margen desde el 2026-11-26.

## Decisión de BI sobre la excepción JDH {#excepcion-jdh-decision}

- **Qué hace:** BI aprueba o rechaza cada solicitud, una sola vez. Aprobada, el margen pedido queda
  como margen mínimo autorizado JDH del apoyo, el apoyo sube de versión y se publica al DWH.
  Rechazada, el apoyo no cambia.
- **Dónde aplica:** Excepciones de margen › pendientes, comparación entre el apoyo original, el
  actual y la propuesta, aprobar y rechazar.
- **Cálculo:**
  ```formula
  precio mínimo del apoyo = (costo − apoyo) / (1 − margen mínimo autorizado)
  ```
- **Excepciones:**
  - Decide quien gestiona Excepciones de margen en BI, y los administradores.
  - Al aprobar se vuelve a exigir que el apoyo siga activo, encendido, sin revisión y vigente, y
    que no haya cambiado desde que BI lo revisó. Si cambió, BI recarga, compara y confirma con el
    valor actual; las demás pendientes siguen pendientes.
  - En un apoyo de tipo Margen mínimo autorizado, el margen aprobado también pasa a ser su margen
    mínimo.
  - El rechazo exige un motivo de 3 a 2.000 caracteres.
  - Una solicitud decidida no se vuelve a decidir. Una solicitud anterior a las reglas v2 sobre un
    apoyo que cambió de tipo se rechaza y se pide de nuevo.
  - Qué cambia en los precios: [Excepción margen mínimo autorizado JDH](apoyos-proveedores.md#apoyo-excepcion-margen-jdh).
    El Cotizador y las listas lo toman al armarse o refrescarse, y el Validador de pedidos lo usa
    como margen objetivo de la línea
    ([Margen objetivo de un apoyo](validador-pedidos.md#validador-margen-objetivo-apoyo)).
  - No tiene vencimiento propio: rige mientras el apoyo esté vigente.
- **Ejemplo:** un apoyo de 500 por unidad sobre un costo de 10.000, con margen autorizado aprobado
  de 10 %: precio mínimo 9.500 / 0,90 = 10.555,56.
- **Desde:** Sin fecha registrada. El margen mínimo autorizado JDH rige desde las reglas v2 de BI
  (2026-11-17).

## Cancelar la excepción JDH de un apoyo {#excepcion-jdh-cancelar}

- **Qué hace:** BI quita el margen mínimo autorizado JDH de un apoyo (y el % JDH o el costo pactado
  JDH de antes de las reglas v2). El apoyo, su proveedor y su historial se conservan.
- **Dónde aplica:** Maestro de apoyos › cancelar aporte JDH.
- **Excepciones:**
  - Solo quien gestiona Excepciones de margen en BI, con un motivo de 3 a 2.000 caracteres.
  - No es anular el apoyo: anular es otra operación y lo saca de todos los cálculos.
  - Cancelar un apoyo que ya no tiene aporte JDH no cambia nada.
  - El cambio se publica al DWH.
- **Desde:** Sin fecha registrada.

## Historial de las excepciones JDH {#excepcion-jdh-historial}

- **Qué hace:** guarda cada paso de cada apoyo: solicitada, aprobada, rechazada, cancelada y los
  cambios del maestro por edición o carga, con el antes, el después, quién y cuándo. Nadie lo puede
  modificar.
- **Dónde aplica:** Excepciones de margen › detalle de la solicitud; Maestro de apoyos › historial
  JDH del apoyo.
- **Excepciones:**
  - La solicitud guarda una foto del apoyo al pedirla, que no cambia aunque después se edite el
    apoyo.
  - Comercial ve solo sus solicitudes; BI ve todas y puede filtrar solo las suyas.
  - El historial completo de un apoyo solo lo ven quienes deciden en BI y los administradores.
  - Se busca por solicitante, motivo, referencia, NIT o nombre del cliente.
- **Desde:** Sin fecha registrada.

## Apoyo interno: de dónde se pide y quién lo pide {#apoyo-interno-origen}

- **Qué hace:** pide un margen apoyado para un cliente (NIT) sobre una o varias referencias de un
  mismo proveedor. Se pide desde una cotización de cliente o desde el panel de solicitudes, por
  cliente y referencia, sin cotización.
- **Dónde aplica:** Cotizador › línea de la cotización (pedir apoyo); Excepciones de margen ›
  nueva solicitud y mis solicitudes.
- **Excepciones:**
  - Desde el Cotizador pide quien gestiona el Cotizador, también un aprobador o un administrador.
  - Desde el panel pide quien gestiona el Cotizador o quien pide excepciones de margen en
    Comercial.
  - Solo desde una cotización de cliente: Actualización de listas y Listas principales no lo
    ofrecen. Un cliente temporal (sin NIT de SIESA) no puede pedir, ni un producto solo para
    cotización.
  - Las referencias deben estar en la cotización y ser todas del mismo proveedor comercial. Si la
    cotización cambió desde que se abrió, hay que recargarla.
  - Desde el panel, el NIT acepta el dígito de verificación y el cliente debe existir en el
    maestro.
  - De 1 a 200 referencias, sin repetir. Se escribe con quién se acordó (hasta 300 caracteres) y
    el motivo (hasta 1.000), los dos obligatorios, y la fecha del pedido (por defecto, hoy).
  - El alcance es siempre el NIT y las referencias: nunca lista de precios, canal, regional ni
    unidad de negocio.
  - Cada referencia guarda cómo estaba la línea al pedir: costo, precio de la oferta, margen con
    los apoyos vigentes y margen mínimo. Una solicitud del panel solo guarda la descripción, la
    unidad y el margen actual.
- **Desde:** Sin fecha registrada. El panel por cliente y referencia rige desde el 2026-11-18
  (decisión de BI) y los aprobadores pueden pedir desde el 2026-11-19.

## Apoyo interno: margen autorizado JDH {#apoyo-interno-margen-jdh}

- **Qué hace:** pide para el cliente un margen menor que su margen actual en cada referencia. El
  margen actual es el margen óptimo del producto en la lista de margen del cliente, el mismo
  objetivo del Cotizador.
- **Dónde aplica:** Cotizador › pedir apoyo; Excepciones de margen › nueva solicitud (primero se
  consulta el margen actual de cada referencia).
- **Cálculo:**
  ```formula
  0 ≤ margen pedido < margen actual del producto para el cliente
  ```
- **Excepciones:**
  - Pedir igual o más que el margen actual no se acepta.
  - Una referencia sin margen en la lista del cliente no se puede pedir: no hay margen actual.
  - Cómo se elige la lista de margen del cliente está en
    [Margen objetivo según el cliente](costos-y-margenes.md#margen-objetivo-por-canal).
  - Se llama «Excepción margen mínimo autorizado JDH» en la bandeja de solicitudes.
- **Ejemplo:** referencia con margen Food Service del 20 % para el cliente: se puede pedir 15 %, no
  20 % ni 22 %.
- **Desde:** 2026-11-18. Decisión de BI: solo se pide un margen menor que el actual.

## Apoyo interno: precio mínimo autorizado JDH {#apoyo-interno-precio-jdh}

- **Qué hace:** en la misma solicitud de excepción JDH, cada referencia pide un margen o un
  precio. Con precio, el comercial escribe el precio por unidad, sin IVA, y al aprobarlo se crea un
  [Precio mínimo autorizado](apoyos-proveedores.md#apoyo-precio-minimo-autorizado) en lugar de un
  Margen mínimo autorizado.
- **Dónde aplica:** Cotizador › pedir apoyo; Excepciones de margen › nueva solicitud y decisión.
- **Cálculo:**
  ```formula
  margen que deja el precio = 1 − costo de la línea ÷ precio pedido
  margen que deja el precio < margen actual del producto para el cliente
  ```
- **Excepciones:**
  - El precio debe ser mayor que cero. Es por unidad de inventario, igual que el precio de la
    línea del cotizador.
  - Desde la cotización se conoce el costo de la línea, así que el precio debe dejar un margen
    menor que el actual (estar por debajo del precio de lista). Desde la bandeja, sin cotización,
    no hay costo: el precio no se compara y lo revisa quien aprueba.
  - Quien aprueba puede cambiar el precio, pero una referencia que pidió precio se aprueba con
    precio y una que pidió margen, con margen.
  - La solicitud de margen proveedor solo pide márgenes.
  - Al aprobarlo, la línea del cotizador queda con precio mínimo = precio aprobado y precio óptimo
    = el de lista.
- **Ejemplo:** costo 80 y margen actual 20 % (precio de lista 100): se puede pedir 95 (deja 15,79 %),
  no 100 ni 120.
- **Desde:** 2026-12-16.

## Apoyo interno: solicitud de margen proveedor {#apoyo-interno-margen-proveedor}

- **Qué hace:** pide para el cliente un mínimo del proveedor más bajo en una referencia cubierta
  por un % Margen Garantizado. Es una excepción que asume el proveedor, no margen que pierde JDH.
- **Dónde aplica:** Cotizador › línea con % Margen Garantizado (pedir margen proveedor);
  Excepciones de margen › bandeja («Solicitud de margen proveedor» y el nombre del proveedor).
- **Cálculo:**
  ```formula
  −100 % < margen pedido < mínimo del proveedor vigente en la línea
  ```
- **Excepciones:**
  - Solo desde una cotización: la línea debe tener aplicado un % Margen Garantizado con mínimo del
    proveedor (el del apoyo o el Mínimo apoyado por proveedor). Si no, se pide un margen
    autorizado JDH.
  - El margen pedido puede ser 0 % o negativo.
  - Cada referencia guarda el apoyo que se baja y el mínimo vigente al pedir.
- **Parámetro:** {{parametro:minimo_apoyado_proveedor}} (Ajuste de criterios), el mínimo de los
  % Margen Garantizado que no traen el suyo.
- **Desde:** 2026-11-23.

## Una solicitud pendiente por referencia {#apoyo-interno-una-pendiente}

- **Qué hace:** no deja pedir una referencia que ya tiene una solicitud pendiente en la misma
  cotización, o para el mismo cliente si se pidió desde el panel.
- **Dónde aplica:** Cotizador › pedir apoyo; Excepciones de margen › nueva solicitud.
- **Excepciones:**
  - Una pendiente desde una cotización no impide pedir la misma referencia desde el panel, ni
    desde otra cotización.
  - Cuando la anterior se decide (o se elimina), se puede volver a pedir.
- **Desde:** Sin fecha registrada.

## Quién aprueba un apoyo interno {#apoyo-interno-aprobadores}

- **Qué hace:** decide quien gestiona el Maestro de apoyos en BI, quien tiene permiso de gestionar
  Aprobación de apoyos internos en cualquier área (aprobadores designados), los administradores y
  Johan Mazo (decide todas, como BI). Además, el director al que se asignó la solicitud (ver
  [Aprobador asignado](excepciones-margen.md#apoyo-interno-aprobador-asignado)). Los
  coordinadores no aprueban.
- **Dónde aplica:** Excepciones de margen › bandeja de apoyos internos (aprobar y rechazar).
- **Excepciones:**
  - Nadie aprueba su propia solicitud: la decide otro aprobador.
  - Aprobación de apoyos internos es un permiso sin pantalla propia. Viene encendido en BI; para
    designar aprobadores en otra área se enciende allí y se le da gestionar al rol.
  - Los aprobadores ven todas las solicitudes; los demás, solo las suyas y las asignadas a ellos.
- **Desde:** Sin fecha registrada. Desde el 2026-11-19 un aprobador también puede pedir, pero no
  decidir lo suyo.

## Aprobador asignado {#apoyo-interno-aprobador-asignado}

- **Qué hace:** quien pide escoge un director del maestro comercial. Esa persona ve la solicitud en
  sus pendientes, recibe una notificación en la campana y la aprueba o rechaza. BI, los
  administradores y Johan Mazo siguen pudiendo decidir todas.
- **Dónde aplica:** Cotizador › solicitar margen autorizado y Excepciones de margen › nueva
  solicitud (campo «Quién aprueba»); Excepciones de margen › asignadas a mí.
- **Excepciones:**
  - La lista son los directores del maestro comercial del DWH (rol Director o Coordinador y
    Director) con correo corporativo; los coordinadores no aparecen ni deciden (2026-12-16). Por
    defecto viene el coordinador del equipo del vendedor del cliente, si además es director.
  - Una solicitud asignada antes a un coordinador ya no la decide él: la deciden BI, los
    administradores o Johan Mazo.
  - Las solicitudes asignadas a Roberto Montoya las deciden los administradores: a ellos les llega
    la notificación y él no las ve como suyas.
  - La persona asignada también adjunta y quita soportes de la decisión.
  - Si la solicitud se parte por proveedor, todas van al mismo aprobador.
  - Las solicitudes pedidas antes del 2026-12-16 no tienen aprobador: las decide BI.
  - La notificación es solo al pedir; la decisión se sigue en la plataforma.
- **Parámetro:** los directores cuyas solicitudes deciden los administradores
  (`INTERNAL_REQUESTS_ADMINS_DECIDE_EMAILS`) y quienes deciden todas como BI
  (`INTERNAL_REQUESTS_REVIEWER_EMAILS`, hoy Johan Mazo) se configuran en el servidor (los cambia
  TI).
- **Desde:** 2026-12-16.

## Decisión: persistente, única vez o rechazo {#apoyo-interno-decision}

- **Qué hace:** el aprobador aprueba de forma persistente (con vigencia) o por única vez (solo el
  día del pedido), o rechaza. Puede ajustar el margen de cada referencia y dejar referencias sin
  aprobar.
- **Dónde aplica:** Excepciones de margen › detalle del apoyo interno (aprobar y rechazar).
- **Excepciones:**
  - Hay que aprobar al menos una referencia; las que no se envían quedan sin aprobar.
  - Margen autorizado JDH: el margen aprobado va de 0 % a menos de 100 %; no se vuelve a comparar
    con el margen actual.
  - Margen proveedor: el aprobado va de −100 % a menos que el mínimo vigente al pedir.
  - Única vez exige una nota. El rechazo exige un motivo y no crea nada.
  - Una solicitud decidida no se vuelve a decidir. Si cambió desde que se abrió, hay que recargar.
- **Desde:** Sin fecha registrada.

## Vigencia y vencimiento del apoyo interno {#apoyo-interno-vigencia}

- **Qué hace:** fija desde y hasta cuándo rige el apoyo que crea la aprobación.
- **Dónde aplica:** Excepciones de margen › aprobar; Maestro de apoyos › vigencia del apoyo
  creado.
- **Cálculo:**
  ```formula
  persistente: desde = la fecha elegida (por defecto, la del pedido); hasta = la elegida (vacía = sin vencimiento)
  única vez:   desde = hasta = fecha del pedido, aunque se apruebe después
  ```
- **Excepciones:**
  - La fecha final no puede ser anterior a la inicial.
  - Vencido, el apoyo deja de aplicar como cualquier otro (ver
    [Vigencia del apoyo](apoyos-proveedores.md#apoyo-vigencia)).
  - Una carga masiva nunca lo empareja, ni lo cuenta como ausente ni lo vence, porque no viene en
    el archivo del proveedor. La renovación diaria de apoyos tampoco lo vence ni lo usa para
    vencer a otro.
- **Desde:** Sin fecha registrada.

## Qué cambia al aprobar un margen autorizado JDH {#apoyo-interno-efecto-jdh}

- **Qué hace:** por cada referencia aprobada crea un apoyo de clase Excepción margen JDH, tipo
  Margen mínimo autorizado, para ese NIT y esa referencia, con el margen aprobado como margen
  mínimo y como margen autorizado, financiado por JDH. Se publica al DWH.
- **Dónde aplica:** Maestro de apoyos (programa «Solicitud de apoyo interno» con su número);
  Cotizador › margen objetivo, margen mínimo y precios de la línea; Validador de pedidos › margen
  objetivo de la línea.
- **Cálculo:**
  ```formula
  margen objetivo de la línea = margen mínimo de la línea = margen aprobado
  precio mínimo = precio óptimo = techo(costo / (1 − margen aprobado))
  ```
- **Excepciones:**
  - En el Cotizador solo aplica si ningún apoyo con dinero del proveedor cubre la línea; si hay
    uno, manda ese y la excepción sale como candidata («Hay un apoyo con dinero»). Entre varias
    excepciones gana la de margen más bajo.
  - Al ser un apoyo del NIT, deja fuera a los apoyos de grupo empresarial de ese cliente (ver
    [Jerarquía de cliente](apoyos-proveedores.md#apoyo-jerarquia-cliente)).
  - La cotización no cambia sola: toma el apoyo al refrescarse. Una cotización enviada, aceptada o
    rechazada no se refresca.
  - En el Validador de pedidos el pedido se compara contra el margen aprobado, para ese cliente y
    referencia, en la fecha del pedido.
  - Nunca se cobra en la Liquidación de apoyos: es margen de JDH.
- **Ejemplo:** costo 10.000 y margen actual 20 % (precio óptimo 12.500; mínimo 12.346 con umbral de
  1 punto). Aprobado al 15 %: precio mínimo y óptimo techo(10.000 / 0,85) = 11.765.
- **Desde:** Sin fecha registrada.

## Qué cambia al aprobar un margen proveedor {#apoyo-interno-efecto-proveedor}

- **Qué hace:** por cada referencia aprobada copia el % Margen Garantizado que se bajó, solo para
  ese NIT y esa referencia, con el mínimo del proveedor aprobado y la vigencia decidida. El apoyo
  base conserva su mínimo para todos los demás.
- **Dónde aplica:** Maestro de apoyos (programa «Solicitud de margen proveedor» con su número);
  Cotizador, Validador de pedidos y Liquidación de apoyos › apoyo de la línea de ese cliente.
- **Cálculo:**
  ```formula
  precio apoyado = costo / (1 − mínimo aprobado)
  apoyo = costo × (margen garantizado − mínimo aprobado) / (1 − mínimo aprobado)
  ```
- **Excepciones:**
  - La copia paga más que el apoyo base, así que es la que toma el Cotizador en la línea de ese
    cliente.
  - En la Liquidación de apoyos la copia reemplaza al apoyo base para ese cliente: nunca se suman.
  - La copia nunca cuenta como cruce con el apoyo base, y la renovación diaria no vence el base
    por ella.
  - Si al aprobar el apoyo base ya no existe, está anulado o dejó de ser % Margen Garantizado, no
    se aprueba: se rechaza y se pide de nuevo.
  - No toca el margen mínimo autorizado JDH.
- **Ejemplo:** costo 1.000, margen garantizado 18 % y mínimo 13 % (apoyo 57,47). Aprobado al 7 %:
  precio apoyado 1.075,27 y apoyo 1.000 × 11 % / 93 % = 118,28 por unidad.
- **Desde:** 2026-11-23.

## Soportes adjuntos de la decisión {#apoyo-interno-adjuntos}

- **Qué hace:** quien decide puede adjuntar a la solicitud la prueba de la decisión (el correo, la
  carta del proveedor). Es opcional y queda solo en la solicitud.
- **Dónde aplica:** Excepciones de margen › detalle del apoyo interno (soportes).
- **Excepciones:**
  - Vale para los dos tipos de apoyo interno, pendientes o ya decididos.
  - Adjunta y quita solo quien decide la solicitud (los aprobadores y la persona asignada). Los
    abren el autor de la solicitud y quienes la deciden.
  - Hasta 10 archivos por carga. El tamaño y los tipos de archivo los limita el gestor
    documental, donde quedan en la carpeta de soportes de apoyos.
  - Los apoyos que crea la aprobación no heredan los soportes.
  - Quitar un soporte borra el archivo, salvo que otro apoyo u otra solicitud lo use.
- **Desde:** 2026-12-14.

## Avisos y seguimiento {#excepcion-avisos}

- **Qué hace:** al pedir, la persona asignada (o los administradores, en las de Roberto Montoya)
  recibe una notificación en la campana de la plataforma. No hay correo, y aprobar o rechazar no
  notifica. Cada uno sigue sus solicitudes en la plataforma.
- **Dónde aplica:** Excepciones de margen › mis solicitudes y pendientes; Cotizador › línea de la
  cotización.
- **Excepciones:**
  - Quien pide ve el estado en mis solicitudes. En una cotización, cada línea muestra la solicitud
    más reciente de esa referencia: estado, decisión y margen aprobado.
  - Los aprobadores ven las pendientes en la bandeja; la persona asignada, en asignadas a mí.
  - Las fechas se muestran en hora de Bogotá.
- **Desde:** Sin fecha registrada. La notificación al aprobador asignado, desde el 2026-12-16.

## Eliminar solicitudes {#excepcion-eliminar}

- **Qué hace:** borra solicitudes pendientes o decididas, de los dos caminos, con su historial o
  sus referencias.
- **Dónde aplica:** Excepciones de margen › eliminar (selección).
- **Excepciones:**
  - Solo el líder o el responsable de BI y los administradores de la plataforma. Los demás
    rechazan.
  - De 1 a 500 por vez, todas o ninguna.
  - Lo ya aprobado se queda: el margen escrito en el apoyo y los apoyos creados por una aprobación
    siguen. Estos últimos quedan sin el vínculo a la solicitud y, desde ahí, una carga masiva los
    trata como cualquier otro apoyo.
- **Desde:** 2026-11-23.
