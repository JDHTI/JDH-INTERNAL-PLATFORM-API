# Actualización de maestros

Panel de Maestros generales (2026-12-07) para actualizar a pedido los datos del DWH de un
maestro, sin esperar la carga programada. Los primeros maestros son Clientes y Productos.

## Qué hace

- **Clientes** lanza la secuencia `clientes_vendedor` del DWH, que tarda unos 12 a 15 minutos.
  - Trae del ERP los terceros, los clientes, los contactos y los criterios.
  - Reconstruye las vistas de clientes, como `consumo.clientes` y `clientes_cartera`.
- **Productos** lanza la secuencia `productos_maestro`, que tarda unos 5 a 6 minutos.
  - Trae el maestro de productos.
  - Reconstruye `dim_producto` y 15 vistas, entre ellas `consumo.productos`, `ventas`,
    `inventario_fecha` y `entradas_compras`.
  - No trae precios de lista.
- **El portal no se queda sin datos.** La publicación del DWH es atómica: las vistas sirven los
  datos anteriores hasta que los nuevos están listos.
- **Solo es manual.** No hay horarios ni sincronización automática.

- **Solo de DWH a plataforma:** si el dato ya está en el DWH, el maestro de productos tiene su propio
  botón (2026-12-22). `POST /commercial/products/sync` encola `commercial-sync-products` y
  `GET /commercial/products/sync` da la última corrida. Pide gestión de `maestros`, no la clave de
  este panel, y no lanza nada en el DWH.

## Permisos

- La clave es `actualizacion-maestros`, encendida por defecto en BI. Un administrador la
  enciende en otra área desde el panel.
- `read` ve el panel y `manage` lanza una actualización.

## Cómo funciona

1. `POST /masters-refresh/run` con `{"masters": ["clientes", "productos"]}` le pide al dwh-api
   que lance cada secuencia (`POST /secuencias/{nombre}/lanzar`).
   - Responde 202.
   - Clientes va siempre antes que Productos.
2. Un proceso en segundo plano revisa `GET /secuencias/{nombre}/estado` cada 45 s
   (`MASTERS_REFRESH_POLL_SECONDS`).
   - Sigue hasta que la secuencia queda `exitosa` o `fallida`, con un máximo de 3 horas
     (`MASTERS_REFRESH_MAX_HOURS`).
   - Reconoce su propia corrida porque el `solicitada_at` del estado es igual o posterior al de
     su lanzamiento.
3. Al terminar, quien la lanzó recibe un aviso en la campana:
   - si salió bien, con la hora de `datos_listos`, que es cuando los datos quedan visibles en
     `consumo`;
   - si falló, con la indicación de que el DWH dejó el detalle en su canal de Teams.
4. Si salió bien, la plataforma también encola sus propias copias de ese maestro, para no
   quedarse con la copia de la mañana:
   - Clientes: `masters-warm-identity` y `commercial-sync-identity`;
   - Productos: `masters-warm-products` y `commercial-sync-products`.

   Para eso se necesita `JOBS_ENABLED`.

Cada actualización queda registrada en `master_refreshes`: quién la pidió, qué maestro, cuándo,
la corrida del DWH y cómo terminó. El DWH solo ve una llamada con la API key.

### Estados

| Estado | Qué significa |
| --- | --- |
| `esperando` | Todavía no se lanzó porque espera a otro maestro (Productos espera a Clientes) |
| `en_cola` | Ya se lanzó; el DWH la tiene esperando detrás de otra secuencia suya |
| `corriendo` | El DWH la está ejecutando |
| `exitosa` | Los datos nuevos ya están en `consumo` |
| `fallida` | El DWH la reportó fallida, el DWH no respondió o pasaron 3 horas sin terminar |

### Reglas del DWH

- **Productos espera a Clientes.** Clientes y Productos comparten un turno de transformación.
  - Si Productos se lanza mientras Clientes corre, el DWH responde 409 con
    `en_curso: ["clientes_vendedor"]`. La actualización queda `esperando` y se relanza cuando
    Clientes termina.
  - Si las dos se piden juntas, Productos espera desde el principio.
- **Una actualización ya en curso no se lanza dos veces.** El resultado dice «Ya hay una
  actualización en curso», como información y no como error. Pasa en dos casos:
  - la plataforma ya tiene una actualización abierta de ese maestro;
  - el DWH responde 409 por la misma secuencia. En ese caso la plataforma sigue esa corrida
    (`joined`).
- **Horas de carga programada:** 06:35, 07:30 a 09:30, 09:35, 13:35 y 15:35. Una actualización
  lanzada a esas horas queda en cola detrás de las cargas programadas. El panel muestra un aviso
  (`warning`), pero no lo impide.

## Endpoints

| Método | Ruta | Permiso | Qué hace |
| --- | --- | --- | --- |
| GET | `/masters-refresh/permissions` | abierto | `can_read` y `can_manage` (responde `false` en vez de 403) |
| GET | `/masters-refresh` | `read` | Tarjeta por maestro (actualización en curso, la última, la última exitosa, estado del DWH en vivo, a quién espera), historial y aviso de horario |
| POST | `/masters-refresh/run` | `manage` | Lanza los maestros pedidos. Responde 202 con un resultado por maestro. Responde 409 si el proceso en segundo plano está apagado y 503 si el DWH no está configurado o no responde |

## Configuración

- **Enlace con el DWH.** Usa el mismo dwh-api del maestro de vendedores:
  - `DWH_PLATFORM_URL`;
  - `DWH_PLATFORM_API_KEY`, que solo se envía en el lanzamiento;
  - `MASTERS_REFRESH_TIMEOUT_SECONDS`.
- **`MASTERS_REFRESH_ENABLED`.** Enciende el proceso en segundo plano. Si está apagado, no se
  lanza nada.
- **Seguimiento:** `MASTERS_REFRESH_POLL_SECONDS` (15 o más) y `MASTERS_REFRESH_MAX_HOURS`.
- **`MASTERS_REFRESH_AREA_SLUG`.** El área del enlace del aviso (`/{área}/actualizacion-maestros`).

El contrato del dwh-api está en DWH-MIGRATION-PLATFORM #178, y la secuencia `productos_maestro`
en el #177.
