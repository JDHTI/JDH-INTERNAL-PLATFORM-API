---
titulo: Delegación de clientes
resumen: Cómo un supernumerario, un reemplazo o una asesora del call center cotiza clientes de otro vendedor sin mover códigos, qué ve cada nivel, desde y hasta cuándo, y qué pasa cuando la delegación termina.
modulos: [delegacion-clientes]
orden: 97
---

Una persona puede trabajar los clientes de otro vendedor por un tiempo sin que se mueva el código
del vendedor titular. Primero se le da una clasificación (qué tipo de apoyo es) y después se le
asignan los vendedores que cubre, con fechas. Quién ve cada cotización en general está en
[Cotizador](cotizador.md#cotizador-quien-ve).

## Clasificación de la persona {#delegacion-clasificacion}

- **Qué hace:** dice qué clientes le abre la delegación. Cada clasificación tiene un nivel:
  - **Asignados:** los clientes de los vendedores que se le asignen.
  - **Todos:** todos los clientes, solo en el Cotizador.
- **Dónde aplica:** Delegación de clientes › clasificaciones y personas.
- **Excepciones:**
  - Vienen tres creadas: Supernumerario y Reemplazo (asignados) y Asesora de call center (todos).
    Se pueden crear otras, pero el nivel no cambia después de creada.
  - Una persona tiene una sola clasificación vigente, con fecha «Desde» y «Hasta» opcional.
  - Desactivar una clasificación le quita el acceso a quienes la tienen.
  - Quitarle la clasificación a una persona termina todas sus delegaciones.
  - El nivel Todos no se le da a quien ya ve todos los clientes por su rol o su área, ni a un
    coordinador con equipo.
  - Clasificar no da el permiso del Cotizador ni el de Actualización de listas: la persona lo
    necesita por su rol, y la pantalla avisa si le falta.
- **Desde:** 2026-12-22.

## Vendedores asignados y vigencia {#delegacion-vigencia}

- **Qué hace:** asigna a la persona los vendedores que cubre. Las fechas «Desde» y «Hasta» son
  obligatorias e incluyen los dos días.
- **Dónde aplica:** Delegación de clientes › vendedores de la persona.
- **Excepciones:**
  - Solo vendedores activos. No se le asigna su propio código, ni el mismo vendedor dos veces en
    fechas que se cruzan.
  - Solo cuenta mientras su clasificación esté vigente.
  - El acceso se cae solo al día siguiente de «Hasta», o de inmediato si se termina a mano.
- **Desde:** 2026-12-22.

## Qué puede hacer con los clientes delegados {#delegacion-alcance}

- **Qué hace:** los clientes de los vendedores asignados se suman a los propios.
- **Dónde aplica:** Cotizador; Actualización de listas; Maestro de apoyos.
- **Excepciones:**
  - **Nivel Todos:** abre todos los clientes solo en el Cotizador. En Actualización de listas y en
    el Maestro de apoyos cuentan sus clientes propios y los de sus vendedores asignados.
  - Nunca abre las listas generales en Actualización de listas.
  - **El Presupuesto comercial no cambia:** el reemplazo no ve ni diligencia el del titular.
  - Un vendedor asignado no da permisos de coordinador.
  - La oferta sale a nombre del vendedor del cliente, no del reemplazo.
- **Desde:** 2026-12-22.

## Cotizaciones hechas por delegación {#delegacion-cotizaciones}

- **Qué hace:** la cotización o actualización de lista que hace el reemplazo queda también para el
  vendedor titular. Cuando la delegación termina, pasa al titular.
- **Dónde aplica:** Cotizador y Actualización de listas › lista y detalle.
- **Excepciones:**
  - **Reemplazo, con la delegación vigente:** la crea, la ve y la edita.
  - **Reemplazo, cuando termina:** solo la ve, con el aviso «La delegación terminó: la cotización
    pasó a…» y el nombre del titular.
  - **Titular:** la ve y la edita, durante la delegación y después; le sale también en «Mías».
  - **Coordinador del titular:** la ve y la edita, como las que crean sus vendedores.
  - **BI:** valida igual que siempre.
  - Si un cliente queda fuera de la cartera porque la delegación terminó, el mensaje dice de qué
    vendedor era y qué día terminó.
- **Desde:** 2026-12-22.

## Quién delega {#delegacion-quien-delega}

- **Qué hace:** quien gestiona el módulo clasifica personas y asigna vendedores; quien solo tiene
  lectura consulta. Cada cambio queda en el historial, con el antes y el después.
- **Dónde aplica:** Delegación de clientes.
- **Excepciones:**
  - Lo gestionan sin configurar nada los administradores, el líder y el responsable de las áreas
    donde el módulo está encendido (BI y Comercial por defecto), y quien tenga el permiso Director
    comercial por nombre.
- **Desde:** 2026-12-22.
