# Rutas de formación

Cada persona sigue la ruta de formación de su área, ordenada por su rol en esa área. Antes va la
inducción general del SIG, que todos leen primero. La API guarda la asistencia y cada intento de
evaluación.

- Módulo: `app/modules/training`. Migraciones `0098_training_routes` y
  `0099_training_route_users` (asignación directa, 2026-11-30).
- Claves del catálogo:
  - `rutas-formacion`: cada área gestiona sus rutas. Está encendida en todas las áreas y no es bloqueada.
  - `gestion-formacion` («Gestión de formación», 2026-11-30): el encargado general gestiona las rutas de todas las áreas. Al principio solo está encendida en TI. No es bloqueada, así que un administrador puede encenderla en otra área, por ejemplo Gestión Humana.
- UI:
  - quien aprende entra en `/induccion`, en la vista general;
  - el área dueña gestiona en «Rutas de formación», en `/[area]/formacion`.
  - El contrato que consume la UI está en `docs/rutas-formacion.md` de internal-platform-ui.

## Modelo

| Tabla | Qué guarda |
| --- | --- |
| `training_routes` | La ruta: `slug`, título, descripción, `owner_area_id`, `is_general` y `published`. La ruta general no tiene área dueña y hay una sola. |
| `training_route_areas` | La audiencia: las áreas cuyos miembros tienen la ruta. El área dueña siempre está. |
| `training_sections` | Los tramos, con `position` y `for_everyone`. |
| `training_section_roles` | Los roles de área (`area_roles`) que ven un tramo que no es para todos. Si se borra el rol, sale del tramo. |
| `training_steps` | Los pasos. `kind` es `documento`, `enlace` o `sig`. `document_id` apunta a `documents` con `ON DELETE RESTRICT`. También guarda `url`, `sig_modulo` y `passing_score` (0–100). |
| `training_questions` | Las preguntas de selección múltiple: `options` en jsonb y `correct_index`. |
| `training_attendance` | Una por persona y paso. Su clave foránea al paso es `RESTRICT`. |
| `training_attempts` | Cada intento calificado: `answers`, `score`, `passed`, `correct_count` y `total`. |
| `training_route_users` | La asignación directa de una ruta a una persona: `assigned_by` (correo) y `assigned_at`. Hay una por ruta y persona. Se borra en cascada con la ruta y con el usuario. |

La migración siembra estas rutas:

- **La ruta general `induccion-general`.** Está publicada y tiene el tramo «Sistema Integrado de Gestión» con tres pasos `sig`:
  - `cultura`: «Cultura, valores y propósito»;
  - `gestion`: «Sistema Integrado de Gestión»;
  - `sst-cumplimiento`: «SST y cumplimiento normativo».
- **Tres cascarones sin publicar y sin roles:**

| Ruta | Dueña | Audiencia | Tramos (★ = para todos) |
| --- | --- | --- | --- |
| Abastecimiento y Logística | `abastecimiento` | abastecimiento | Políticas del área ★, Almacenamiento, Distribución, Abastecimiento |
| Comercial y Call Center | `comercial` | comercial, call-center | Políticas comerciales ★, Especialistas comerciales |
| Administrativa, Financiera y TI | `ti` | ti, contabilidad, tesoreria, cartera | Políticas contables ★, Compras administrativas ★, Mesas de ayuda ★, Ciberseguridad ★ |

Si el área dueña de un cascarón no existe, la migración lo salta. Un área de la audiencia que no
existe se omite.

## Reglas

Las reglas puras están en `domain/entities.py` y sus pruebas en `tests/modules/training/test_rules.py`.

- **Asignación.**
  - Todos tienen la ruta general.
  - Una ruta de área le toca a quien es miembro (`area_members`) de un área de la audiencia.
  - Esa persona ve los tramos `for_everyone` y los que listan su rol en esa área.
  - El responsable de un área que no es miembro con rol no recibe la ruta.
- **Asignación directa.**
  - Quien gestiona la ruta (con `manage` en el área dueña, también los administradores) puede asignarla a personas puntuales, sean del área que sean.
  - La persona asignada así ve **todos** los tramos, sin importar `for_everyone` ni los roles.
  - Si alguien la tiene por área y además directa, gana la directa.
  - Quitar la asignación no borra la asistencia ni los intentos. Si la persona sigue en la audiencia, conserva la ruta con sus tramos de rol.
  - `RouteProgress.assigned_directly` dice si la persona la tiene así.
- **Qué rutas lista `GET /training/me`.** Las publicadas que le tocan a la persona, por área o directamente, y en las que ve al menos un paso, ordenadas por título. Una ruta sin publicar no aparece aunque esté asignada.
- **Bloqueo.**
  - Dentro de una ruta, los pasos se desbloquean en orden.
  - Las rutas de área quedan bloqueadas (`locked: true`) hasta completar la general.
  - Un paso bloqueado responde 409.
  - Un paso que no le toca a la persona, o cuya ruta no está publicada, responde 404.
- **Paso completo.** La persona confirmó asistencia y, si el paso tiene evaluación, aprobó un intento. Su `completed_at` es la asistencia, o el primer intento aprobado si hay evaluación.
  - Si a un paso ya completado le agregan evaluación, vuelve a `attended` hasta que la persona la apruebe.
  - Los intentos aprobados antes de cambiar el cuestionario siguen contando.
- **Vista previa.** Los administradores y moderadores de la plataforma ven `preview: true`, todas las rutas publicadas, todos los tramos y nada bloqueado. Su asistencia e intentos se guardan como los de cualquiera.
- **Calificación.**
  - La hace el servidor: `score` = aciertos / preguntas × 100, redondeado hacia arriba en .5.
  - El intento aprueba si `score ≥ passing_score`.
  - La evaluación se abre cuando la persona confirma asistencia, y los intentos son ilimitados.
  - `correct_index` nunca sale en las rutas de quien aprende.
- **Documento del paso.**
  - `GET /training/steps/{id}/download-url` firma el mismo enlace que `/documents/{id}/download-url`.
  - Usa un `DocumentService` con `UnrestrictedAreaAccess`, así que no pide el permiso `documentos`.
  - Basta con que el paso le toque a la persona y esté desbloqueado.
- **Documentos en uso.** Documentos responde 409 al borrar un documento que usa un paso. Lo revisa antes de borrar el archivo de S3, para que el borrado rechazado no deje la entrada sin archivo.

## Gestión

Todo vive bajo `/areas/{slug}/training`.

- **`GET /permissions`** queda abierto y responde `{ can_read, can_manage }` sin 403.
- **Los demás endpoints** pasan por `require_permission("rutas-formacion")` y el servicio revisa el área:
  - `read` en el área para leer;
  - `manage` para escribir y para el reporte.
  - Como en todo módulo, el líder del área y su responsable tienen `manage`.
- **404:**
  - una ruta, un tramo o un paso de otra área;
  - la ruta general, que nunca aparece en gestión.
- **Audiencia y roles.**
  - El área dueña siempre queda en la audiencia, aunque el PATCH no la envíe.
  - `role_ids` debe ser de áreas de la audiencia (si no, 422).
  - Quitar un área de la audiencia quita sus roles de todos los tramos.
- **Pasos.**
  - Gestión solo crea pasos `documento` (un documento del área dueña) o `enlace` (http o https). Si no, 422.
  - La evaluación se reemplaza completa y los intentos anteriores se conservan. `passing_score: null` con `questions: []` la quita.
  - Cada pregunta tiene de 2 a 6 opciones.
- **Asignación directa** (todo pide `manage`):
  - `GET /routes/{id}/assignees` devuelve `[{ user_id, name, email, assigned_by, assigned_at }]`, ordenada por nombre.
  - `POST /routes/{id}/assignees` recibe `{ user_ids: [] }` y responde 201 con la lista completa. Es idempotente. Un usuario que no existe o está inactivo da 422.
  - `DELETE /routes/{id}/assignees/{user_id}` responde 204, también si la persona no estaba asignada.
  - `GET /people?q=` devuelve hasta 20 usuarios activos por nombre o correo, como `[{ id, display_name, email }]`. Con `q` vacío devuelve `[]`.
  - `RouteAdmin` lleva `assignee_count`.
- **Selector de documentos (`GET /routes/{id}/documents?q=&page=&size=`).**
  - Busca en el repositorio del área dueña de la ruta, con la misma forma de `/documents/search`: `{ items, total, page, size, pages }`.
  - No pide el permiso `documentos` de esa área, pero sí `manage` sobre las rutas.
- **Borrado.** Una ruta, un tramo o un paso con asistencia responde 409. En ese caso se despublica la ruta.
- **Orden.** `PUT …/order` recibe todos los tramos o pasos, cada uno una vez (si no, 422).
- **Reporte (`GET /routes/{id}/report`).**
  - Tiene una fila por miembro activo de las áreas de la audiencia, también quien aún no tiene pasos asignados.
  - También tiene una fila por cada persona asignada directamente, aunque no sea de la audiencia. La fila lleva `assigned_directly: true` y todos los pasos asignados. Si no está en la audiencia, `area_name` es `""` y `role_name` es `null`.
  - Quien está en dos áreas de la audiencia tiene una sola fila, con las áreas y los roles separados por coma.
  - `hire_date` sale del directorio de empleados.
  - En cada celda, `passed` dice si algún intento aprobó: es `false` en pasos sin evaluación.
  - `completed_steps` cuenta los pasos asignados y completos.
- **CSV (`?format=csv`).**
  - Separado por `;`, en UTF-8 con BOM.
  - Tiene una fila por paso asignado y por intento; un paso sin intentos tiene una fila.
  - Columnas: nombre, correo, área, rol, asignación (`área`, `directa` o `área y directa`), fecha de ingreso, tramo, paso, asistencia, número y fecha del intento, puntaje, correctas, preguntas y aprobado.

## Encargado general (`/training/admin`)

- Son los mismos endpoints de gestión, con las mismas respuestas, sobre las rutas de todas las áreas.
  - Usa el permiso `gestion-formacion` en cualquier área donde esté encendido: `read` para ver y `manage` para escribir, asignar y ver el reporte.
  - Tener `rutas-formacion` no da este alcance, ni `gestion-formacion` da el de `/areas/{slug}/training`.
- **Crear.** `POST /training/admin/routes` recibe `{ owner_area_slug, title, description?, audience_area_slugs }`. Sin un área dueña que exista, responde 422.
- **`RouteAdmin.owner_area`.** Lleva `{ slug, name }` en los dos alcances.
- **Reglas.** Aplican todas, igual que por área:
  - el documento de un paso debe ser del área dueña de la ruta;
  - lo que tiene asistencia responde 409;
  - sacar un área de la audiencia quita sus roles;
  - la ruta general no aparece.
- **Implementación.** Es el mismo servicio (`TrainingManagementService`), que recibe `slug=None` para este alcance. Los endpoints salen de una sola fábrica (`_management_router`) montada en los dos prefijos.

## Desarrollo

- Las pruebas HTTP (`tests/modules/training/test_http.py`) usan `REAL_PERMISSION_GATES = True` con los dobles en memoria.
- `test_repository_postgres.py` corre contra PostgreSQL migrado a head con `COSTS_TEST_DATABASE_URL`. No lo apuntes a la base compartida.
- `induccion` quedó reservado como slug de área, porque es una ruta general de la UI.

## Despliegue

1. La API va primero y la UI después. Hasta que la API tenga el módulo, `/training/me` responde 404 y la UI muestra «No pudimos cargar tu ruta».
2. `alembic upgrade head` crea las tablas y siembra las rutas.
3. En `/ti/administracion/permisos`, dar `read` o `manage` sobre `rutas-formacion` a los roles que arman rutas. El líder y el responsable del área ya lo tienen.
4. En `/ti/administracion/areas`, crear los roles de cada área y asignar a las personas con su rol. Eso enciende su ruta.
