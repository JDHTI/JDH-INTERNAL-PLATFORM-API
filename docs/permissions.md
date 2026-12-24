# Permisos del espacio de trabajo

Cada endpoint del espacio de trabajo (`/[area]/...` en la UI) exige un permiso de módulo además
del límite de tráfico. Hay dos capas: roles globales con bypass y roles de área que conceden
módulos. La vista general (`/directory/*` público, `/users/me`, `/auth/*`, `GET /areas` propias,
`/clientes`, `/permissions/me` y `/permissions/catalog`) sigue abierta a toda sesión.

## Roles globales

| Rol | Qué puede |
| --- | --- |
| `owner` | Todo. Es el único que nombra o quita `admin` y `moderator`. Hay exactamente uno (índice `uq_users_single_owner`), no se puede desactivar ni degradar, y la sincronización del directorio nunca lo bloquea |
| `admin` | Todo en todas las áreas, y el panel de permisos (roles, permisos, miembros, áreas). No cambia roles globales |
| `moderator` | Lee todo en todas las áreas, los usuarios y la bitácora de permisos. Nunca escribe |
| `user` | Por defecto. Solo lo que le den sus roles de área |

- **Quién es owner.** El owner es `PLATFORM_OWNER_EMAIL` (por defecto `analista.ti@jdh.com.co`). La migración `0041` lo asigna si el usuario ya existe. Si no, se corre `scripts/set-owner.py --email ...` después de su primer ingreso o de la sincronización del directorio. El script transfiere el rol y el owner anterior queda como admin.
- **Cambiar un rol global.** Se hace con `PATCH /users/{id}` y `role` en `admin|moderator|user`.
  - Solo el owner puede cambiar un rol global. Cualquier otro recibe 403.
  - Desactivar o degradar al owner responde 409.
  - `owner` no se asigna por API.
  - Se sigue protegiendo al último administrador activo, y el owner cuenta como administrador.
- **Usuarios de desarrollo.** El usuario del bypass de desarrollo es `admin`. El seed de desarrollo deja al analista como `owner`.

## Roles de área

- **Permisos del rol.** Cada rol de un área lleva una lista de `(módulo, acción)` (`area_role_permissions`).
  - `read` permite consultar y descargar.
  - `manage` permite crear, editar, aprobar y configurar, e incluye `read`.
  - El módulo `*` es el área completa.
- **Rol líder.** Cada área tiene exactamente un rol líder (`area_roles.is_leader`, índice único
  parcial `uq_area_roles_one_leader`). Toda área nueva nace con él, como "Líder de área".
  - Tiene todos los permisos del área (`*` manage). La resolución lo trata como acceso completo
    aunque falte la fila de permisos.
  - No se puede eliminar ni cambiar sus permisos: `DELETE` y `PUT .../permissions` responden 409.
  - Se puede renombrar (en BI se llama "Director BI").
  - La API lo marca con `is_leader` en `GET /areas/{slug}/roles` (sale primero), en `my_role` de
    `GET /areas` y en `/permissions/me`.
- **Los demás roles.** Son libres: se crean sin permisos y aceptan cualquier módulo del área en
  `read` o `manage`, o el área completa con `*`. Se pueden renombrar y borrar si no tienen miembros.
- **Un rol por área.** Una persona tiene un rol por área (`area_members`).
- **Personas que nunca han entrado.** La sincronización del directorio crea a cada cuenta de Entra
  como usuario, así que se asigna por correo a quien nunca ha iniciado sesión. El primer inicio de
  sesión reutiliza ese usuario (mismo tenant y object id) y conserva sus áreas.
- **Cambios en vivo.** Los permisos se resuelven en cada request, sin caché: un cambio aplica en la
  siguiente llamada de la persona.
- **Responsable.** El responsable del área gestiona toda su área.
- **Reglas por registro.** Siguen dentro de cada módulo: el caso asignado o creado en PQRSF, la cotización propia o el proyecto creado.

### Catálogo (`app/modules/areas/domain/catalog.py`)

La columna "Área" es dónde está activo cada módulo **por defecto**. Un administrador lo activa o
desactiva en cualquier área desde el panel (ver "Módulos por área").

| Área | Módulo | `read` | `manage` |
| --- | --- | --- | --- |
| todas | `documentos` | carpetas, búsqueda, descarga | crear, editar, borrar, colores de etiqueta |
| ti | `gestion-formacion` | todas las rutas de formación de todas las áreas, con su detalle (`/training/admin`) | crear rutas para cualquier área, editarlas, asignar personas, reporte y CSV |
| todas | `rutas-formacion` | las rutas de formación que el área es dueña, opciones de áreas y roles (`/areas/{slug}/training`) | crear, editar, publicar y borrar rutas, tramos, pasos y evaluaciones; reporte y CSV. Seguir la propia ruta (`/training`) no pide permiso |
| ti | `proyectos` | proyectos, épicas, tareas, tablero en vivo | crear, editar, archivar. El borrado sigue siendo del creador, del responsable o de un admin |
| ti | `monitoreo` | tablero general y aplicativos | registrar, editar, borrar, chequear |
| ti | `datawarehouse` | las pantallas del monitoreo del DWH | pedir una carga |
| calidad | `pqrsf` | todos los casos en solo lectura, sugerencias, contactos, feedback, certificados, envíos | asignar, catálogos, ajustes, certificados, envíos |
| calidad | `planes-accion` | toda la matriz P.04, indicadores y exportación a Excel | crear acciones (a mano o desde un caso), correcciones, causas, plan, calificar eficacia, nuevo intento, procedencias. Sin el módulo, un responsable ve sus acciones, marca sus filas y sube evidencias |
| sst, ambiental | `formatos` | los formatos del SIG del área, sus inspecciones con respuestas y archivos, el Excel original vacío o con una inspección (`/formats`) | registrar inspecciones y adjuntar soportes a las propias. Encendido en un área sin formatos propios, su gente registra los de SST (los operadores del montacargas); los de Ambiental solo se ven desde Ambiental |
| sst, ambiental | `gestion-formatos` | lo mismo que `read` de `formatos` | guardar el Excel original de cada versión en el gestor documental, cargar históricos desde Excel, anular inspecciones y adjuntar o quitar soportes de cualquiera |
| comercial | `cotizador` | cotizaciones, clientes, reglas, exportar | cotizar |
| bi | `cotizador` | igual | validar, devolver y marcar como cargada |
| call-center | `cotizador` | sus cotizaciones (el líder, las de todo el área); cualquier cliente | cotizar a cualquier cliente (rol «Operador call center», 2026-11-23) |
| bi, comercial | `delegacion-clientes` | clasificaciones, personas clasificadas, sus vendedores asignados, buscador de vendedores y bitácora (`/customer-delegations`, 2026-12-21) | crear y editar clasificaciones, clasificar y desclasificar personas, asignar, extender y terminar vendedores. También lo gestiona quien tiene `comercial-director` por nombre (los directores), sin concederlo. Clasificar no da el cotizador. Ver [delegacion-clientes.md](delegacion-clientes.md) |
| comercial (bloqueado) | `comercial-director` | — (no tiene pantalla) | director (2026-11-23): ve todas las cotizaciones de cliente, clientes y apoyos, y edita solo las suyas. Solo cuenta concedido **por nombre**; `*` no lo da. El líder y el responsable de Comercial lo tienen sin hacer nada. Un coordinador no necesita clave: el maestro comercial `consumo.supervisores` le da su equipo (`consumo.equipos`), por su correo o por un vínculo hecho en `/ti/administracion/vendedores` |

**Roles de Comercial** (migración `0083_commercial_roles`, 2026-11-23):

| Rol | Permisos | Qué hace |
| --- | --- | --- |
| Líder de área | `*` manage, `comercial-director` manage (explícito) | todo en Comercial |
| Director | `comercial-director` manage; `read` en `cotizador`, `apoyos`, `solicitudes-apoyos`, `validador-pedidos`, `mapa-comercial`, `maestros`, `documentos` | ve todas las cotizaciones de cliente, clientes y apoyos; no edita |
| Coordinador | `read` en los mismos módulos, salvo `manage` en `cotizador` (`0116`, 2026-12-10) | ve el trabajo de su equipo (el del maestro `consumo.supervisores`). En el cotizador cotiza y tiene permiso completo sobre lo que crean sus vendedores, también las cotizaciones de clientes temporales y las vacías; no valida. En los demás módulos no edita |

`maestros` solo se ve en Comercial si un administrador lo enciende allí. A mano queda asignar las
personas a cada rol.

**Vista comercial** (`/api/v1/commercial-view`, 2026-12-18): BI y los administradores de la
plataforma (owner, admin) actúan como un vendedor activo, un coordinador o un director del
maestro comercial, para ver Comercial como esa persona y trabajar como ella. Mientras dura:

- valen los permisos de la persona: los de su usuario si tiene (por correo), si no el rol de
  Comercial de su tipo («Asesor comercial», «Coordinador», «Director»). El rol global se
  pierde: un administrador no lo es dentro de la vista;
- valen sus clientes: los códigos del vendedor, los equipos del coordinador, todos para el
  director;
- lo que se hace es real y el autor (`created_by` y demás) sigue siendo el usuario real; la
  campana también es la suya;
- dura ocho horas o hasta salir, se guarda en Redis por usuario y la cookie
  `internal_platform_view` solo avisa que hay que buscarla. Entrar y salir quedan en el registro
  de permisos (`commercial_view_started`, `commercial_view_ended`). Quien deja de ser BI o
  administrador sale solo en su siguiente petición. Detalle en
  [vista-comercial.md](vista-comercial.md).

**Delegación de clientes** (`/api/v1/customer-delegations`, 2026-12-21): una persona
clasificada (supernumerario, reemplazo, asesora del call center) trabaja los clientes de los
vendedores que se le asignen, o todos en el cotizador con una clasificación `all`. Llega al
cotizador, a la actualización de listas y a la lectura de apoyos; **nunca al presupuesto
comercial**, y un vendedor delegado nunca da poderes de coordinador. El titular y su coordinador
ven y editan lo hecho por delegación. Detalle en [delegacion-clientes.md](delegacion-clientes.md).

**Maestro de productos en Comercial** (migración `0108_comercial_role_grants`, 2026-12-04): los
asesores veían el histórico de alzas con sus costos.

- **Asesor comercial:** su `*:manage` cambia por la lista de lo que usa: `cotizador`,
  `actualizacion-listas`, `apoyos`, `solicitudes-apoyos`, `presupuesto-comercial` y
  `rutas-formacion` con `manage`, y `maestros` con `read` (solo el catálogo). Así no hereda las
  claves `productos-*`.
- **Director y Coordinador:** `read` en las cuatro claves `productos-*`.
- **Módulos nuevos:** un módulo que se encienda después en Comercial ya no les llega solo a los
  asesores: hay que concedérselo en `/ti/administracion/permisos`.
- **Márgenes para el asesor** (migración `0124_advisor_product_margins`, 2026-12-15): el Asesor
  comercial recibe `productos-margenes: read` y ve los márgenes generales de cada producto. El
  usuario aceptó que el margen y el precio de lista permiten deducir el costo. No recibe ninguna
  vista de alzas.

Los directores del maestro comercial, nacionales y «Coordinador y Director», llevan el rol
**Líder de área** de Comercial (decisión de Daniel, 2026-11-24). Ven todo por ese rol, no por su
fila en `consumo.supervisores`: el maestro no dice qué cubre cada director.

Cada coordinador entra por su correo en `consumo.supervisores` (2026-11-24). Hay que vincularlo a
mano en dos casos:

- Su correo en la plataforma es otro. En el maestro hay correos genéricos, como
  `COORDINADOR.COMERCIAL@`.
- No tiene correo en el maestro.

Un coordinador sin equipo en el maestro no ve a nadie, hasta que se le complete el equipo.

**Eliminar para siempre** (2026-11-23):
- **Qué incluye:** borrado masivo de apoyos y borrado de solicitudes de apoyo (JDH e internas).
- **Quién:** solo el **líder del área de apoyos** (BI: su rol líder o su responsable) y los
  **administradores de la plataforma** (owner, admin). No lo da ningún permiso de módulo, ni
  siquiera `*` manage; el moderador tampoco.
- **Dónde está:** `AreaLeaderPolicy` en `areas/infrastructure/policies.py`.
| bi | `actualizacion-listas` | actualizaciones de listas, búsqueda de listas, staging y cargas | crear y editar actualizaciones de cualquier lista **salvo las principales** y marcar ítems «Por validar». Desde un rol de BI (`QUOTATIONS_APPROVER_AREA_SLUG`): validar ítems, descargar el staging y marcarlo cargado |
| bi (bloqueado) | `listas-principales` | el tablero de las listas principales (`LIST_UPDATES_MAIN_LISTS`), staging, cargas e impuesto licor | armar y refrescar las listas, poner precios en cualquiera de ellas y marcar ítems «Por validar» |
| bi (bloqueado) | `validacion-listas` | — (no tiene pantalla) | validar los ítems de las listas principales, descargar el staging y marcarlo cargado (analistas y líder de BI) |
| bi (bloqueado) | `impuesto-licor` | — (no tiene pantalla; también abre la vista del impuesto) | cambiar el impuesto licor de todas las listas y generar su plano de inmediato, sin validación; marcarlo cargado o anularlo (colaboradores puntuales) |
| bi, comercial | `validador-pedidos` | lotes, órdenes, reglas | cargar, aprobar, umbral, revalidar, borrar. `manage` vale desde un rol de BI o de Comercial. `ORDER_VALIDATION_MANAGER_AREA_SLUG` lo limita a un área si se fija |
| bi, comercial | `apoyos` | maestro de apoyos, perfiles, adjuntos | crear, editar, anular, cargas masivas |
| comercial, bi | `solicitudes-apoyos` | solicitudes (en comercial, solo las propias) | comercial solicita; bi aprueba y rechaza |
| bi (se enciende en otras áreas para designar) | `aprobacion-apoyos-internos` | — (no tiene pantalla) | aprobar o rechazar los apoyos internos pedidos desde la cotización (persistente o única vez). También deciden los gestores de `apoyos` en BI. Quien cotiza los pide (también un aprobador, que no aprueba los propios) |
| comercial | `mapa-comercial` | mapa de prospectos, ficha, zonas, rutas | cargar el archivo mensual, corregir ubicación, marcar visitas, crear y editar zonas y rutas. El responsable de una ruta marca sus visitas sin `manage` |
| bi (se enciende en otras áreas) | `maestros` | los maestros generales activos en el área (proveedores comerciales y legales, clientes, productos; `/commercial`); descarga. En productos, **solo el catálogo**: márgenes y vistas de alzas van con las claves `productos-*` (2026-12-04) | editar producto o proveedor, cargar márgenes; ver los campos personales |
| bi, abastecimiento, comercial | `productos-margenes` | — (no tiene pantalla) márgenes, notas e impuesto al licor en el maestro de productos (sin ella el API los manda vacíos e ignora sus filtros); plantilla de márgenes y lista de precios de empleados (costo MDE1) | — |
| bi, abastecimiento (excluido de comercial) | `productos-alzas` | — (no tiene pantalla) vista «Histórico de alzas» del maestro de productos, con costos (`/commercial/price-increases`, opciones, Excel). También la abren `acumulado-alzas` y `alzas-proveedor` | las ediciones siguen siendo de los gestores del histórico |
| bi, abastecimiento (excluido de comercial) | `productos-analisis-alzas` | — (no tiene pantalla) vista «Análisis de alzas» (`/commercial/price-increases/analysis`) y su comunicado de alzas (`/analysis/notice`). También la abre `acumulado-alzas` | generar el lote de cargue a SIESA desde el análisis sigue siendo de los gestores del histórico |
| bi, abastecimiento (excluido de comercial) | `productos-lotes-alzas` | — (no tiene pantalla) vista «Lotes de cargue» (`/commercial/price-increases/siesa-loads`). También la abre `acumulado-alzas` | confirmar y anular siguen siendo de los gestores del histórico |
| comercial | `productos-cambios-precio` | — (no tiene pantalla) vista «Cambios de precio» del maestro de productos, **sin costos**: variación %, estado y precios óptimos sugeridos por canal (`/commercial/price-changes` y sus opciones). Desde el 2026-12-18 la lee **todo miembro de Comercial** con un rol, asesores incluidos (`member_read`), sin conceder nada rol por rol | — (solo lectura) |
| abastecimiento | `analisis-entradas` | entradas de compra contra la cotización vigente (`/costs/entries`), motivos | asignar el motivo de una línea o de varias a la vez |
| abastecimiento | `novedades-compras` | bandeja de novedades (`/costs/novelties`), su historial y la nota crédito | asignar motivo, registrar o quitar la nota crédito, editar el catálogo de motivos |
| abastecimiento | `alzas-proveedor` | solicitudes de alza de los proveedores, plantilla, soporte, comunicado y novedades de proveedor (`/costs/supplier-novelties`) con su comunicado | cargar, crear, editar, aprobar y rechazar alzas |
| abastecimiento | `acumulado-alzas` | histórico y análisis de alzas (`/commercial/price-increases`), comunicado de alzas desde el análisis, lotes de cargue a SIESA y sus archivos | generar (desde el histórico o desde el análisis), confirmar y anular lotes de cargue a SIESA, cargar el libro del área, marcar alzas como cargadas en SIESA, poner o quitar la fecha de SIESA (igual que `maestros` en BI) |
| abastecimiento | `configuracion-costos` | «Ajuste de criterios» (`/costs/settings`): el umbral de novedad de las entradas, su historial y el incremento de costo de BI (solo lectura) | cambiar el umbral (±1 % por defecto); al cambiarlo se reclasifican las novedades guardadas |
| abastecimiento | `pendientes-pedidos` | líneas de los pedidos cumplidos con sus KPIs, motivos y responsables, opciones de filtros, tablero, desgloses, Pareto, estado de la ABCD y cargas del libro del área (`/service-level`) | asignar o quitar motivos (uno o en bloque), cargar el libro del área con los motivos históricos, crear, renombrar y desactivar motivos, recalcular la ABCD |
| abastecimiento | `nivel-servicio` | tablero de nivel de servicio por C.O. y día, desgloses, Pareto, ABCD y motivos (`/service-level`); no ve el detalle de líneas | — |
| abastecimiento | `nivel-servicio-proveedores` | líneas de las órdenes de compra cumplidas con sus KPIs, estado de entrega, orden original, motivos, opciones, novedades por orden y tiempos de entrega (`/supplier-service-level`) | asignar o quitar motivos de incumplimiento y de faltante, escribir observaciones, corregir la orden original a mano, crear, renombrar y desactivar motivos, cambiar y cargar los tiempos de entrega |
| abastecimiento | `novedades-entrega-proveedores` | órdenes con líneas incumplidas por C.O. + proveedor + orden y sus líneas (`/supplier-service-level`) | asignar el motivo de incumplimiento a todas las líneas incumplidas de una o varias órdenes |
| abastecimiento | `tablero-proveedores` | tablero de proveedores: tarjetas OTIF, cantidades, valor y líneas, y tablas por proveedor, referencia, clase ABCD, motivo y C.O. (`/supplier-service-level/dashboard`); no ve el detalle de líneas ni las órdenes | — |
| bi, abastecimiento | `inventarios` | sección «Ventas e inventarios»: inventario por C.O. y segmento de bodega contra la venta a costo de la ventana, días de inventario, referencias agotadas con venta, sobreinventario y sin venta, el detalle por referencia y las opciones de filtros (`/inventory`); también el buscador de proveedores (`/commercial/suppliers`) | — |
| bi, abastecimiento | `odc-pendientes` | sección «Ventas e inventarios»: órdenes de compra pendientes por antigüedad y por proveedor, NIT, C.O., bodega, grupo de producto u orden, con lead time pactado y real, sus líneas y el CSV (`/purchases/pending`); las opciones de filtros (`/inventory/options`) y el buscador de proveedores | — |
| bi, abastecimiento | `compras-ingresadas` | sección «Ventas e inventarios»: entradas de almacén menos devoluciones a proveedor por mes, proveedor, NIT, C.O., bodega o grupo de producto, y el CSV (`/purchases/received`); las opciones de filtros y el buscador de proveedores | — |
| bi, abastecimiento | `ventas-margenes` | sección «Ventas e inventarios»: venta, venta a costo y margen bruto por día, mes o año y por C.O., bodega, grupo de producto, proveedor, canal o referencia, el CSV y el estado de la copia (`/sales`); las opciones de filtros y el buscador de proveedores | — |
| bi, abastecimiento | `resumen-360` | debajo de «Resumen del área»: inventario, días, capital comprometido y neto, cuentas por pagar a proveedores, ventas, ODC y compras de un período, con márgenes y gráfica (`/summary360`); las opciones de filtros y el buscador de proveedores | — |
| bi | `ajuste-costos` | factor de costo por familia, umbral de negociación y sucursal del proveedor por C.O., con su historial (`/cost-settings`) | cambiar parámetros y reglas de sucursal |
| bi | `ajuste-margenes` | margen por proveedor y canal, excepciones, proveedores sin configurar, historial, plantilla y opciones del formulario (`/margin-rules`) | cambiar márgenes de proveedor, cargar la plantilla, crear, cambiar o quitar excepciones y recalcular |
| bi | `reglas-negocio` | las reglas de negocio de los módulos de BI, con los valores vigentes de Ajuste de criterios (`/business-rules`) | — (los documentos cambian con el código) |
| bi (bloqueado) | `liquidacion-apoyos` | liquidación de apoyos del mes por proveedor, referencia y venta; Excel (`/support-settlements`) | recalcular y cerrar el mes vencido. Reabrir un mes cerrado: solo el líder o responsable de BI y los administradores (`AreaLeaderPolicy`) |
| bi, comercial | `presupuesto-comercial` | venta, margen y clientes por vendedor contra su presupuesto, historial, plantilla y Excel (`/commercial-budget`), en el alcance de ventas de cada persona | diligenciar y cargar el presupuesto de los vendedores de su alcance y sincronizar las ventas. Cerrar y reabrir un mes: solo los líderes o responsables de BI y de Comercial y los administradores (`COMMERCIAL_BUDGET_LEADER_AREA_SLUGS`) |
| bi, comercial | `seguimiento-ventas` | la venta del mes por cliente, vendedor, proveedor y producto, contra el año anterior, y el avance del presupuesto (`/sales-tracking`), en el alcance de ventas de cada persona. Lo lee **todo miembro de BI y de Comercial** con un rol (`member_read`), sin conceder nada rol por rol ni pedir `presupuesto-comercial` | — (solo lectura) |
| bi (se enciende en otras áreas) | `actualizacion-maestros` | el panel: estado de Clientes y Productos en el DWH y el historial de actualizaciones (`/masters-refresh`) | lanzar la actualización de un maestro en el DWH |
| bi (se enciende en otras áreas) | `maestro-vendedores` | plantilla «Maestro Vendedores JDH» y el historial de cargas (`/vendor-master`) | subir el maestro de vendedores al DWH (dwh-platform) |

`/commercial/*` también lo leen `apoyos`, `cotizador`, `actualizacion-listas`,
`validador-pedidos` y las cuatro claves de Costos, porque esas pantallas buscan proveedores y
productos. `productos-cambios-precio` también pasa ese gate: abre `/commercial/price-changes` y
sus opciones, y los buscadores sin gate propio (proveedores, clientes, productos sin márgenes),
nunca las vistas con costos. El área Abastecimiento la crea la migración `0081` con tres roles: «Líder de área»
(`*`), «Analista de costos» (las cuatro claves) y «Comprador» (`novedades-compras`).

`/quotations/*` lo abren `cotizador`, `actualizacion-listas` y `listas-principales`: comparten
los endpoints, y el servicio revisa cada cotización contra el módulo de su tipo (`kind`), así que
tener uno no abre las de los otros. `/price-list-updates/*` (revisión por ítem, staging, cargas e
impuesto licor) lo abren `actualizacion-listas` y `listas-principales`.

**Módulo bloqueado** (`locked=True` en el catálogo): solo se enciende en sus áreas por defecto. El
panel no lo deja encender en otra (`set_area_module` responde 422) y una fila guardada en otra área
no cuenta. `listas-principales`, `validacion-listas` e `impuesto-licor` están bloqueados a BI, así
que un comercial nunca los recibe, aunque tenga `actualizacion-listas`.

**Lectura de todos los miembros** (`member_read` en el catálogo, 2026-12-18): en un área donde el
módulo está encendido, cualquier miembro con un rol lo lee aunque su rol no tenga el permiso; el
rol solo decide `manage`. Apagar el módulo en el área lo quita para todos. Hoy solo
`productos-cambios-precio` (Comercial). Las notificaciones siguen la misma regla: el aviso de
alza aprobada («costos.alza-aprobada») ahora llega a todo Comercial, asesores incluidos.

**Área excluida** (`excluded_areas` en el catálogo, 2026-12-15): el módulo nunca se enciende en
esas áreas, haya lo que haya guardado. El panel responde 422 con el mismo error que para un módulo
bloqueado, un permiso del rol no se puede conceder y una fila o un permiso guardados antes no
cuentan. Las tres vistas con costos de las alzas (`productos-alzas`, `productos-analisis-alzas`,
`productos-lotes-alzas`) excluyen a `comercial`: sus directores y coordinadores ven «Cambios de
precio» (`productos-cambios-precio`), sin costos. La migración `0123` les pasó el permiso nuevo a
los roles de Comercial que tenían `productos-alzas` y borró sus permisos y filas de
`area_modules` de las tres claves.

**Agregar un módulo** sigue la skill del proyecto
[`modulo-con-permisos`](../.claude/skills/modulo-con-permisos/SKILL.md): catálogo, gate, política,
contenedor, límite de tráfico, plantilla y página en la UI, y esta tabla.

Un permiso guardado sobre un módulo que salió del catálogo no da nada: `my_modules` y los permisos
de un rol o de una persona no lo muestran, y desaparece de la base la próxima vez que se guardan los
permisos del rol. No hace falta migración para retirar un módulo.

**No son módulos.** La administración de la plataforma (`/users*`, `/roles`, `/sites`,
`/directory/admin/*`, `/pqrsf/requests*`, `/jobs`, escrituras de áreas, roles, miembros, permisos y
módulos) solo depende del rol global. Un rol de área nunca debe conceder administración.

## Módulos por área (`area_modules`)

- **Activar o desactivar.** `PUT /areas/{slug}/modules/{module}` con `{enabled, config}` guarda la
  decisión de un administrador. Sin fila, vale el catálogo, así que la migración `0046` no cambia nada.
- **Volver al valor por defecto.** `DELETE /areas/{slug}/modules/{module}` borra la decisión y el
  módulo sigue de nuevo al catálogo (`is_default=true`). Es idempotente.
- **Qué cambia al desactivar.** El módulo sale de `my_modules` de todos (el menú) y del catálogo de
  permisos del área. Los gates lo cierran a los miembros, también al líder; owner, admin y moderador
  siguen pasando. Los permisos de los roles que lo mencionan **se conservan** y vuelven a valer al
  reactivarlo.
- **Qué cambia al activar.** El área puede conceder el módulo a sus roles (antes daba 422). El
  líder y el responsable lo tienen de una vez.
- **Configuración.** Solo `maestros` la lleva:
  - `{"masters": ["clientes", "productos"]}` limita el área a esos maestros; sin lista, todos.
  - Los maestros salen del estándar de maestros generales (ver [masters.md](masters.md)); un
    maestro fuera del estándar da 422.
  - Los demás módulos no aceptan configuración (422).
- **Bitácora.** Cada cambio queda como `module_toggled` con antes y después; el restablecimiento lleva
  además `reset: true`.
- **Proyectos.** Ya no usa `PROJECTS_AREA_SLUGS`: se habilita por área como cualquier módulo.
- **Significado de `manage`.** Donde un módulo tiene dueño (`QUOTATIONS_*`, `PQRSF_MANAGER_AREA_SLUG`,
  `SUPPLIER_SUPPORTS_MANAGER_AREA_SLUG`, `ti` para monitoreo y datawarehouse), el setting sigue
  decidiendo qué área gestiona. La activación decide dónde se ve y se lee.

## Cómo se aplica

- **Lectura en la presentación.** `require_permission(*módulos, action="read")`
  (`app/modules/areas/presentation/dependencies.py`) protege los routers. Basta con tener uno de los
  módulos en cualquier área donde exista.
  - Va a nivel de router en commercial, perfiles, cargas y adjuntos de apoyos,
    solicitudes, monitoreo del DWH, monitoreo de aplicativos con el tablero, y feedback, certificados
    y envíos de PQRSF.
  - Va por endpoint en el validador de pedidos, el cotizador y el router principal de apoyos.
    `GET .../permissions` queda abierto: la UI lo lee y debe responder `false`, no 403.
  - En PQRSF, `GET /cases/suggestions` y `GET /pqrsf/supplier-contacts` exigen `pqrsf` read. El
    resto del seguimiento sigue protegido por las reglas por caso (`CaseAccess`), porque quien radica
    un caso o lo vende lo sigue aunque no sea de Calidad.
- **Escritura en los servicios.** Cada servicio decide la escritura con su política.
  `PermissionPolicy(areas, área, módulo)` (`app/modules/areas/infrastructure/policies.py`)
  reemplaza a `AreaManagerPolicy`, que queda como alias. `is_manager` pregunta `manage` y `can_read`
  pregunta `read`.
- **Documentos y proyectos.** `AreaService.authorize(slug, principal, module, action)` pasa el módulo
  y la acción. `module=None` conserva la regla anterior de pertenecer al área.
- **Moderador.** Pasa toda lectura. En PQRSF ve todos los casos sin trabajarlos.

## Panel de permisos (UI: `/ti/administracion/permisos`)

| Método y ruta | Quién | Uso |
| --- | --- | --- |
| `GET /permissions/catalog` | autenticado | Módulos activos que puede conceder cada área, las acciones y el comodín |
| `GET /permissions/modules` | admin o moderador | Todos los módulos y, por área, `{enabled, config, is_default}` |
| `PUT /areas/{slug}/modules/{module}` | admin | `{enabled, config}`. 404 si el módulo no existe; 422 si la configuración no aplica |
| `DELETE /areas/{slug}/modules/{module}` | admin | Vuelve al valor del catálogo y responde ese estado. 404 si el módulo no existe |
| `GET /permissions/me` | autenticado | Rol global y, por área, `{módulo: acción}`. La UI arma el menú con esto |
| `GET /areas/{slug}/roles/{role_id}/permissions` | admin o moderador | Permisos de un rol |
| `PUT /areas/{slug}/roles/{role_id}/permissions` | admin | `{grants: [{module, action}]}` reemplaza todos los permisos. 422 si se da un permiso nuevo sobre un módulo que no existe o está apagado en el área; 409 en el rol líder. Desde el 2026-11-19, un permiso ya guardado sobre un módulo apagado se conserva tal cual, se reenvíe o no (no cuenta mientras esté apagado), y uno sobre un módulo retirado del catálogo se borra |
| `GET /permissions/users/{user_id}` | admin o moderador | Áreas, rol y permisos de una persona |
| `GET /permissions/audit` | admin o moderador | Bitácora: `area_slug`, `target_user_id`, `action`, `offset`, `limit` |
| `GET /areas` | autenticado | Cada área trae `my_modules` |
| `/areas/{slug}/roles`, `/areas/{slug}/members` | admin | Crear roles y asignar personas |
| `PATCH /users/{id}` | admin. Solo el owner cambia el rol | Rol global y estado |

La bitácora (`permission_events`) registra estas acciones: `area_created`, `role_created`,
`role_renamed`, `role_deleted`, `role_permissions_set`, `member_added`, `member_role_changed`, `member_removed`,
`module_toggled`, `global_role_changed`, `user_deactivated` y `user_activated`. Cada registro guarda el actor, el área,
la persona y el detalle de antes y después.

## Despliegue

- **Migración `0041_permissions`.** A **todo rol de área existente** le da `*` manage. Hasta ahora
  cualquier miembro gestionaba todo en su área, así que el despliegue no cambia lo que hacen los
  miembros. Después, los admins estrechan cada rol desde el panel.
- **Migración `0044_area_leader_role`.** Marca el rol líder de cada área: el que tiene "líder" o
  "director" en el nombre; si no hay, "Acceso completo", renombrado "Líder de área"; si tampoco hay,
  uno nuevo. Le deja exactamente `*` manage. Los demás roles conservan sus permisos.
- **Migración `0046_area_modules`.** Crea `area_modules` vacía: todo sigue como el catálogo.
- **Lecturas cerradas.** Quien no es miembro de ningún área pierde las lecturas que antes estaban
  abiertas: lotes del validador de pedidos, apoyos y adjuntos, maestros comerciales, contactos de
  proveedores y sugerencias de PQRSF.
- **Pruebas.** En las pruebas, los gates de lectura pasan por defecto (`tests/conftest.py`), igual que
  el contador de tráfico. Un módulo que prueba los gates declara `REAL_PERMISSION_GATES = True`.
