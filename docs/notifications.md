# Notificaciones de la vista general

El módulo `notifications` lleva a cada empleado lo que se publica en Strapi: la campana, la página
`/notificaciones` y Web Push. Reemplaza al de INTRANET-JDH-API con el mismo contrato: la misma
carga de la ingesta y los mismos nombres de campo en la campana.

## Cómo llega una notificación

1. **Ingesta.** Al publicar una noticia o un evento, Strapi hace `POST /api/v1/notifications/ingest`
   con la cabecera `X-Jdh-Ingest-Secret`. El secreto es `NOTIFICATIONS_INGEST_SECRET`, el mismo que
   ya tiene el CMS; si está vacío, la ingesta queda apagada y responde 503.
2. **Repetición segura.** La clave `(fuente, fuenteId, idempotencyKey)` hace inofensivo un
   reintento: responde `duplicada: true`. Republicar con un `publishedAt` nuevo cambia la clave y
   vuelve a notificar.
3. **Inmediata o programada.**
   - Sin `programadaPara`, la notificación sale de una vez. Los destinatarios son la audiencia en
     ese momento y el push se envía enseguida.
   - Con `programadaPara`, el despacho la envía cuando llega su hora.
   - Si el despacho llega con más de 24 h de retraso, la cancela y nunca la envía tarde.
4. **Recordatorio de eventos.** Un evento con `recordatorioDiasAntes` y `fechaEvento` programa además
   un recordatorio a las 08:00 (`NOTIFICATIONS_TIMEZONE`), esa cantidad de días antes, salvo que esa
   hora ya haya pasado.
5. **Audiencias.** Se arman con el directorio:
   - `TODOS` llega a los empleados activos.
   - `SEDE` toma ids de sede del directorio.
   - `AREA` toma nombres de departamento, sin distinguir mayúsculas.
   - `EMPLEADOS` toma ids de empleado.
   - `GET /notifications/ingest/audiences` lista las sedes y las áreas con su tamaño, para el editor de
     Strapi.
6. **Personas sin empleado.** Un invitado o el usuario de desarrollo no reciben las de Strapi.

## Avisos de la plataforma (campana del espacio de trabajo)

Los módulos avisan a otras áreas con `NotificationService.notify(tipo, ...)` (fuente `PLATAFORMA`).
- **Tipos.** Están en código, en `notifications/domain/catalog.py`. Cada tipo dice qué áreas lo
  reciben por defecto y qué páginas abre.
- **Destinatarios.** En cada área, las personas activas que pueden leer uno de los módulos del tipo.
  Quien hizo la acción no lo recibe, y una persona en dos áreas lo recibe una sola vez.
- **Ruteo.** TI podrá cambiar las áreas (tablas `notification_routes` y `notification_type_settings`).
  Sin una fila, aplica el valor por defecto del catálogo.
- **Tipos de hoy:**
  - `costos.alza-aprobada`, al aprobar un alza de proveedor (`docs/costos.md`). Por defecto va a
    Comercial; desde el 2026-12-18 a todos sus miembros, porque todos leen «Cambios de precio».
  - `cotizaciones.solicitud-lista` (2026-12-18), cuando un comercial envía a validación una
    cotización para crear o actualizar su lista. Por defecto va a BI y abre la cotización en
    Actualización de listas › Cotizaciones (o en el Cotizador, para quien solo lo tiene).
  - `listas.solicitud-actualizacion` (2026-12-18), cuando se envía a validación una
    actualización de lista (nunca las Listas principales). Por defecto va a BI.
  - `listas.actualizacion-cargada` y `cotizaciones.lista-cargada` (2026-12-23), cuando BI marca
    cargada en SIESA una actualización o la lista de una cotización, sola o con otras. Son
    **personales** (`notify(only=...)`): le llegan solo a quien la creó y a quien la envió a
    validación, nunca a quien la cargó. Las áreas del tipo (Comercial y BI) solo definen qué
    página abre cada persona; apagar el tipo en el ruteo las calla.
  - Si el aviso falla, la solicitud queda igual: solo se anota en el log.
- **Tiempo real.** `WS /notifications/live` empuja `notification.created`, `notification.read` y
  `notification.dismissed` a las pestañas abiertas. `ambito=workspace|general` separa las dos
  campanas.

## Cuánto dura una notificación (2026-12-14)

Aplica a las dos campanas:
- **No leída:** se queda hasta que la persona la lea o la elimine.
- **Leída:** sale de la campana 30 días después de leída.
- **Eliminar:** puede ser una sola, todas las leídas o, con `todas=true`, la campana completa con
  las no leídas incluidas. Desaparece de inmediato y no vuelve.
- **Purga diaria:** el job `notifications-purge` (00:25, `docs/jobs.md`) borra de forma definitiva:
  - las filas eliminadas y las leídas hace más de 30 días;
  - los avisos enviados que ya nadie conserva, con su adjunto. Un aviso con menos de un día de
    creado se espera, porque sus destinatarios pueden estar entrando todavía.
  - Una programada que aún no sale nunca se borra.

Como la purga corre una vez al día, una leída puede verse hasta 31 días.

## Notificaciones de prueba de TI (temporal, 2026-12-14)

Sirven para probar la campana, el tiempo real y el push:
- **Envío.** Un administrador de la plataforma manda un título, un mensaje y un adjunto opcional a
  todas las personas activas de un área. Por defecto también le llega a quien la envía
  (`incluirme`).
- **Formato.** Son avisos `PLATAFORMA` de tipo `ti.prueba`, que no están en el catálogo ni en el
  ruteo.
- **Adjunto.** Admite los mismos archivos que el soporte de un alza: PDF, imagen, Excel o Word, de
  hasta 10 MB, con antivirus. Se guarda en `notificaciones/{id}/adjunto` del bucket. Solo lo
  descargan quienes tienen la notificación en su campana.

## Endpoints (`/api/v1/notifications`)

| Método y ruta | Quién | Respuesta |
| --- | --- | --- |
| `GET` (`page`, `pageSize` 1–50, `soloNoLeidas`, `ambito`) | autenticado | `{items: [{id, titulo, resumen, href, fuente, tipo, datos, leida, creada_en}], total, page, pageSize, no_leidas}` |
| `GET /count` (`ambito`) | autenticado | `{no_leidas}` |
| `PATCH /{id}/read` | autenticado | 204 |
| `PATCH /read` (`ambito`) | autenticado | 204; marca todas |
| `DELETE /{id}` | autenticado | 204; la quita de la campana de quien llama |
| `DELETE` (`ambito`, `todas`) | autenticado | 204; quita las leídas o, con `todas=true`, todas |
| `GET /{id}/attachment` (`inline`) | quien la tiene en su campana | el archivo; 404 si no es suya o no tiene adjunto |
| `POST /test` (multipart: `area`, `titulo` ≤200, `mensaje` ≤500, `incluirme`, `adjunto?`) | administrador | `{id, area, destinatarios}`; 403, 404 si el área no existe, 422 |
| `WS /live` | autenticado | campanas en tiempo real |
| `GET /push/public-key` | autenticado | `{clave}`; `null` si push está apagado |
| `POST /push/subscriptions` | autenticado | 204. Recibe `{endpoint, p256dh, auth, expirationTime?}` |
| `DELETE /push/subscriptions?endpoint=` | autenticado | 204 |
| `POST /ingest` | Strapi (secreto) | `{id, estado, duplicada, destinatarios, recordatorioId}` |
| `GET /ingest/audiences` | Strapi (secreto) | `{sedes: [{id, nombre, empleados}], areas: [{nombre, empleados}]}` |

`href` lleva a la página de la vista general: `/noticias/{slug}`, `/eventos/{slug}` o `/perfil`.
En un aviso de la plataforma, `href` es la página del módulo de cada persona y `datos` trae los
valores del aviso. Si hay adjunto, `datos.adjunto` trae `{nombre, tipo, tamano}`.

## Push

Web Push con VAPID (`pywebpush`):
- **Encendido.** Push funciona cuando están las tres variables `PUSH_VAPID_PUBLIC_KEY`,
  `PUSH_VAPID_PRIVATE_KEY` y `PUSH_VAPID_SUBJECT` (`mailto:...`).
- **Envío.** Va en lotes de 25 a los navegadores de los destinatarios.
- **Navegadores caducados.** Si el servicio de push responde 404 o 410, el navegador se olvida.
- **Fallos.** Un fallo de push nunca quita la notificación de la campana.

## Configuración

| Variable | Por defecto | Uso |
| --- | --- | --- |
| `NOTIFICATIONS_INGEST_SECRET` | vacío | Secreto compartido con Strapi. Vacío apaga la ingesta |
| `NOTIFICATIONS_DISPATCH_ENABLED` | `false` | Enciende el despacho de las programadas |
| `NOTIFICATIONS_DISPATCH_INTERVAL_SECONDS` | `60` | Cada cuánto revisa el despacho |
| `NOTIFICATIONS_TIMEZONE` | `America/Bogota` | Zona de las 08:00 de los recordatorios |
| `PUSH_VAPID_PUBLIC_KEY`, `PUSH_VAPID_PRIVATE_KEY`, `PUSH_VAPID_SUBJECT` | vacíos | Web Push |

## Strapi

El CMS ya manda la misma carga y la misma cabecera. Solo cambia la URL:
`http://platform-api:8000/api/v1/notifications/ingest`, desde la red `intranet-jdh_default`.
`NOTIFICATIONS_API_URL` del stack de borde debe apuntar ahí.
