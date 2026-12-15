# Reglas de negocio de BI: documentación centralizada

Fecha: 2026-12-15. Repos: API (`JDH-INTERNAL-PLATFORM-API`) y UI (`JDH-INTERNAL-PLATFORM`).

## Intención

BI quiere un apartado en la plataforma que centralice **todas** las reglas de negocio de sus
módulos. Para cada regla debe quedar claro:

- qué hace;
- dónde aplica: módulo y pantalla;
- cómo se calcula, con la fórmula cuando la hay;
- sus excepciones.

El objetivo es tener mapeadas las excepciones y reglas especiales que hoy tiene la plataforma (por
ejemplo, los tipos de apoyo). Así BI puede entender un número sin preguntar ni leer código.

Hoy esas reglas viven en dos lugares:

- los comentarios del código, cada uno con la fecha y la decisión de BI que lo originó;
- los `.md` técnicos de `docs/` (uno por módulo).

Los `.md` técnicos mezclan las reglas con endpoints, tablas, tareas y mediciones, y no tienen un
formato común.

## Decisiones del usuario

- **Fuente:** archivos `.md` en el repo de la API, fieles al código. La UI los consume en vivo;
  no se editan desde la plataforma.
- **Enfoque B:** un `.md` de reglas por tema o módulo, con formato fijo, en una carpeta nueva.
  Los `.md` técnicos actuales se quedan para desarrollo.
- **Alcance inicial (2026-12-15):**
  - Entran los módulos propios de BI y los que comparte con Comercial.
  - De los que comparte con Abastecimiento, solo Ventas y márgenes y los de Productos.
  - Inventarios, ODC pendientes y Compras ingresadas no aplican todavía.
  - Los módulos que solo tiene Abastecimiento entran después.
- **Barra lateral, en todas las áreas:** primero van los módulos propios del área.
  - «Operación» y «Documentación» quedan al final como **módulos del sistema**: los que no son
    requerimiento de ningún área. Al inicio son Proyectos y Gestor documental.
  - Los módulos de un área que hoy están en «Operación» se reclasifican en secciones del área
    (decisión del usuario, 2026-12-15).
- **Revisión:** BI revisa después de publicar. Los ajustes se hacen en PR siguientes, sin
  bloquear la publicación.

## Objetivos

- Cada regla de los módulos de BI documentada con el formato fijo de abajo.
- Los valores que BI ajusta en Ajuste de criterios se muestran con su valor vigente, no
  escritos a mano.
- Búsqueda por texto en todas las reglas y enlace directo a una regla.
- El formato se valida en las pruebas de la API, así que un `.md` mal formado no se despliega.

## No objetivos

- Editar las reglas desde la plataforma.
- Módulos que solo tiene Abastecimiento: Costos, Nivel de servicio, Nivel de servicio
  proveedores. Tampoco los de TI, Calidad o SST.
- Reemplazar o reescribir los `.md` técnicos de `docs/`.
- Fórmulas con tipografía matemática (LaTeX o KaTeX).

## Anti-objetivos (sería un fracaso aunque funcione)

- Una regla documentada que dice algo distinto de lo que hace el código.
- Valores escritos a mano que quedan viejos cuando BI cambia un parámetro.
- Texto técnico para BI: endpoints, nombres de tablas o columnas, nombres de funciones, números
  de PR.

## Enfoques considerados

- **A. Servir los `.md` técnicos actuales tal cual.** Es lo más rápido, pero BI leería detalle
  técnico y no hay un formato común para encontrar la fórmula ni las excepciones. Descartado.
- **B. Un `.md` de reglas por tema con formato fijo, en una carpeta nueva.** Elegido por el
  usuario. Cumple el objetivo, sigue siendo Markdown versionado con el código y permite índice y
  búsqueda.
- **C. Cada regla como registro estructurado (YAML o JSON).** Permite filtrar mejor, pero es más
  rígido de escribir y revisar. Descartado: el formato fijo de B, validado en pruebas, da índice
  y búsqueda sin eso.

## Diseño

### Contenido: `docs/reglas/`

Un archivo por tema. Varios módulos comparten reglas (el costo y el margen aplican en el
cotizador, las listas, el validador y los apoyos), así que hay un documento transversal y los
demás lo enlazan en lugar de repetirlo.

| Archivo | Módulos (claves del catálogo) |
|---|---|
| `costos-y-margenes.md` (transversal) | costo efectivo, incremento por familia, elección del margen por lista, canal y unidad de negocio (Mayoristas con vendedor MASIVO FOOD), mínimo y óptimo, redondeos |
| `apoyos-proveedores.md` | `apoyos`: tipos de apoyo (% Margen Garantizado, Precio neto, $ Costo apoyado, actividades temporales…), con las fórmulas de cada uno y el mínimo del proveedor |
| `excepciones-margen.md` | `solicitudes-apoyos`, `aprobacion-apoyos-internos` |
| `liquidacion-apoyos.md` | `liquidacion-apoyos` |
| `cotizador.md` | `cotizador` |
| `actualizacion-listas.md` | `actualizacion-listas` |
| `listas-principales.md` | `listas-principales`, `validacion-listas`, `impuesto-licor` |
| `validador-pedidos.md` | `validador-pedidos` (recomposición por proveedor, actividades temporales, umbral) |
| `ajuste-criterios.md` | `ajuste-costos`: cada parámetro, qué mueve y dónde |
| `presupuesto-comercial.md` | `presupuesto-comercial` |
| `maestro-vendedores.md` | `maestro-vendedores` |
| `maestros.md` | `maestros`, `actualizacion-maestros`, `productos-margenes`, `productos-alzas`, `productos-analisis-alzas`, `productos-lotes-alzas` |
| `ventas-margenes.md` | `ventas-margenes` |

Fuera por ahora: `inventarios`, `odc-pendientes` y `compras-ingresadas` (decisión del usuario),
y los módulos que solo tiene Abastecimiento.

**Mi decisión:** «los módulos comerciales» son los que BI comparte con Comercial: Cotizador,
Validador de pedidos, Maestro de apoyos, Excepciones de margen y Presupuesto comercial. No
entran los que solo tiene Comercial, como Mapa comercial o Director comercial.

### Formato de un archivo

Al inicio va un encabezado YAML entre `---`:

```yaml
---
titulo: Validador de pedidos
resumen: Cuándo un pedido retenido se libera y cómo se recompone su margen con los apoyos.
modulos: [validador-pedidos]
orden: 70
---
```

Le sigue una introducción corta en prosa (opcional). Después va una sección `##` por regla:

````markdown
## Recomposición según cómo liquida el proveedor {#recomposicion-liquidacion}

- **Qué hace:** suma al margen de cada línea el apoyo que el proveedor reconoce.
- **Dónde aplica:** Validador de pedidos › vista principal (columna «Margen recompuesto PV») y
  detalle del pedido.
- **Cálculo:**
  ```formula
  apoyo reconocido = mín(apoyo completo, descuento del pedido / (1 − descuento))
  margen recompuesto = margen de la línea + apoyo reconocido   (tope: margen óptimo)
  ```
- **Excepciones:**
  - Proveedores que liquidan completo ({{proveedores_liquidacion_completa}}): se reconoce el
    apoyo completo aunque el pedido no traiga el descuento.
  - Actividades temporales: solo cuentan con el descuento de pie de factura de SIESA, para
    todos los proveedores.
- **Parámetro:** proveedores de Ajuste de criterios › Proveedores que liquidan el apoyo completo.
- **Desde:** 2026-12-14. Decisión de BI: los demás proveedores solo reconocen lo que el
  comercial montó en el pedido.
````

Reglas del formato, validadas por una prueba de la API:

- **Obligatorios** en cada regla: `Qué hace`, `Dónde aplica`, `Desde`.
  - **Mi decisión:** si el código y los `.md` no registran la fecha ni la decisión, `Desde` dice
    «Sin fecha registrada». Nunca se inventa una fecha.
- **Fiel al código:** la regla describe lo que hace el código hoy.
  - Si se sabe que BI decidió otra cosa y no está implementada, se agrega
    `- **Pendiente:** …` con la diferencia.
  - Ejemplo: la audiencia de la última venta de la lista 002.
- **Opcionales:** `Cálculo`, `Excepciones`, `Parámetro`, `Ejemplo`, `Pendiente`. Se escriben solo si aplican.
  No se pone «No aplica».
- **Id de la regla:** `{#id}`. Es único en todo el contenido, en minúsculas y con guiones, y
  sirve para enlazar a la regla.
- **Fórmulas:** van en bloques ` ```formula `, en texto plano. Se usan palabras de negocio, no
  nombres de variables del código.
- **Enlaces:** a otra regla con `[texto](archivo.md#id)`. El enlace debe existir.
- **Valores vigentes:** van entre `{{…}}` y deben estar en el registro de valores (abajo).
- **Prohibido** en el texto, y verificado por la prueba con patrones simples:
  - rutas `/v1/`;
  - nombres de tabla con guion bajo entre comillas invertidas, como `` `quotation_lines` ``;
  - referencias a PR (`#123`).

### Valores vigentes

La API reemplaza los marcadores `{{…}}` al servir el documento:

- `{{parametro:<clave>}}`: un parámetro de Ajuste de criterios, con formato de lectura. Por
  ejemplo `umbral_variacion_listas` → «1 %», `incremento_costo_generales` → «0,4 %» y
  `minimo_apoyado_proveedor` → «13 %».
- `{{proveedores_liquidacion_completa}}`: la lista de proveedores que liquidan completo, con
  código y nombre.
- `{{sucursales_proveedor}}`: las reglas de sucursal del proveedor por C.O.

El registro de marcadores vive en el módulo nuevo. Quien lo construya puede agregar marcadores
para otros valores configurables que encuentre, por ejemplo el umbral del validador de pedidos.

Si Ajuste de criterios no responde, se muestra el valor por defecto del código seguido de
«(valor por defecto)», y la respuesta trae `valores_vigentes: false`.

### API: módulo `business_rules`

- **Lectura de archivos.**
  - Los archivos se leen de `docs/reglas/` al primer uso y quedan en memoria; cambian solo con
    un despliegue.
  - Hoy `.dockerignore` excluye `docs` y el `Dockerfile` no la copia. Hay que agregar
    `!docs/reglas` al `.dockerignore` y `COPY docs/reglas ./docs/reglas` al `Dockerfile`.
- **Permiso.** Módulo nuevo del catálogo: `reglas-negocio`, «Reglas de negocio», área `("bi",)`.
  - `read` ve todo el contenido. No hay `manage`.
  - Quien tiene el módulo ve todas las reglas de BI, también las de márgenes. El módulo solo
    está encendido en BI.
  - Sigue el estándar de la skill `modulo-con-permisos`.
- **Endpoints:**
  - `GET /v1/business-rules` devuelve los documentos en el orden de `orden`:
    `[{slug, titulo, resumen, modulos: [str], reglas: [{id, titulo}]}]`.
  - `GET /v1/business-rules/{slug}` devuelve un documento:
    `{slug, titulo, resumen, modulos, markdown, reglas: [{id, titulo}], valores_vigentes: bool}`.
    - `markdown` llega sin el encabezado YAML y con los marcadores ya reemplazados.
    - Responde 404 si el slug no existe.
- **Pruebas:**
  - cada archivo de `docs/reglas/` cumple el formato;
  - los ids son únicos;
  - los enlaces entre documentos existen;
  - todo marcador está en el registro y todo parámetro de `cost_settings.PARAMETERS` tiene su
    marcador;
  - las claves de `modulos` existen en el catálogo de áreas;
  - los endpoints respetan el permiso.

### UI: página «Reglas de negocio»

- **Ruta y navegación.** Ruta `/<area>/reglas-negocio`, categoría «Documentación», icono de
  libro.
- **Barra lateral, en todas las áreas.** Primero los módulos propios del área. «Operación» y
  «Documentación» quedan al final como secciones de los **módulos del sistema**, los que no son
  requerimiento de ningún área.
  - En `MODULE_CATEGORIES`, «Operación» pasa a estar justo antes de «Documentación». No hace
    falta un orden distinto por área.
  - Los módulos de un área que hoy están en «Operación» o «Documentación» se reclasifican así
    (propuesta mía, sujeta al usuario):

  | Módulo (área) | Sección hoy | Sección nueva |
  |---|---|---|
  | Proyectos (TI, del sistema) | Operación | Operación |
  | Gestor documental (todas, del sistema) | Documentación | Documentación |
  | Rutas de formación (todas) | Documentación | Documentación |
  | Reglas de negocio (BI, nuevo) | — | Documentación |
  | PQRSF, Planes de acción, Auditorías (Calidad) | Operación | Sistema de gestión |
  | Mapa comercial (Comercial) | Operación | Gestión comercial |
  | Solicitudes de soporte, Inventario de equipos (TI) | Operación | Soporte TI (nueva) |
  | Pagos a proveedores, Conciliación bancaria (Tesorería) | Operación | Tesorería (nueva) |
  | Cuentas por cobrar, Acuerdos de pago (Cartera) | Operación | Cartera (nueva) |
  | Causación, Cierres mensuales (Contabilidad) | Operación | Contabilidad (nueva) |
  | Campañas, Material POP (Mercadeo) | Operación / Documentación | Mercadeo (nueva) |

  - Las secciones nuevas van antes de «Reportes» en `MODULE_CATEGORIES`. Las de Tesorería,
    Cartera, Contabilidad y Mercadeo hoy solo tienen filas «Próximamente».
- **Diseño:**
  - **A la izquierda:** el índice de documentos, con sus reglas desplegables.
  - **Arriba:** un buscador que filtra por título y texto en todas las reglas. La página carga
    los 13 documentos; son pocos.
  - **Al centro:** el documento renderizado.
    - Cada regla es una tarjeta con sus campos: «Qué hace», «Dónde aplica», «Cálculo»,
      «Excepciones», «Parámetro» y «Desde».
    - Los bloques `formula` se muestran en un recuadro monoespaciado.
    - Las tablas se muestran como tablas.
- **Enlaces:**
  - Cada regla tiene un ancla (`#id`) y un botón «Copiar enlace».
  - Los enlaces entre documentos navegan dentro de la página.
- **Valores vigentes.** Si `valores_vigentes` es `false`, se muestra un aviso discreto: «Algunos
  valores son los de por defecto: no se pudo leer Ajuste de criterios».
- **Librería:** `react-markdown` con `remark-gfm` para las tablas. Hoy la UI no tiene renderizador
  de Markdown.
- Sin edición.

```
┌ Reglas de negocio ─────────────────────────────────────────────┐
│ [ Buscar regla…                                   ]             │
├───────────────────────┬─────────────────────────────────────────┤
│ Costos y márgenes  ▾  │ Validador de pedidos                     │
│   Costo efectivo      │ Cuándo un pedido retenido se libera…     │
│   Margen por canal    │ ┌─────────────────────────────────────┐ │
│ Apoyos proveedores ▸  │ │ Recomposición según cómo liquida… 🔗 │ │
│ Validador de pedidos ▾│ │ Qué hace  …                          │ │
│   Recomposición …     │ │ Dónde aplica  Validador › …          │ │
│   Actividades temp.   │ │ Cálculo  ┌──────────────────────┐    │ │
│ …                     │ │          │ apoyo reconocido = … │    │ │
│                       │ │ Excepciones  …                       │ │
│                       │ │ Desde  2026-12-14 · decisión de BI   │ │
└───────────────────────┴─────────────────────────────────────────┘
```

### Mantenimiento

- Cuando un PR de la API cambia una regla de BI, actualiza su ficha en `docs/reglas/` en el
  mismo PR.
- Se agrega a `docs/module-guideline.md`, y a la lista de verificación de la skill `pr`, si
  aplica.
- La prueba de formato no detecta una regla sin documentar. Eso queda en la revisión del PR.

### Cómo se redacta el contenido

- **Fuentes:** los comentarios del código (las fechas y decisiones de BI están ahí), los `.md`
  técnicos de `docs/` y las memorias de proyecto.
- **Redacción:** en español llano para BI, como en las respuestas de este chat. Cada fórmula se
  verifica contra el código antes de escribirla.
- **Ejemplos:** cuando la regla es numérica, conviene uno corto con datos reales (como la
  referencia 28530 del margen óptimo).
- **Valores:** no se copian valores que BI ajusta. Van con marcador.

### Revisión del contenido

- Quien construye verifica cada fórmula contra el código antes de publicar.
- BI revisa después de publicar (decisión del usuario). Sus correcciones llegan como ajustes y
  se aplican en PR siguientes.

### Entrega

- **PR 1 de la API:** módulo, permiso, endpoints, registro de valores, prueba de formato,
  `Dockerfile` y `.dockerignore`, más los documentos transversales y de mayor uso:
  `costos-y-margenes.md`, `apoyos-proveedores.md`, `validador-pedidos.md` y
  `listas-principales.md`.
- **PR de la UI:** la página y el cambio de orden de la barra lateral. Se mergea después del
  PR 1 de la API.
- **PR 2 de la API:** el resto de los documentos de la tabla. No necesita cambios en la UI.

## Lo que queda a quien construye

- La redacción de cada regla y su orden dentro del documento.
- Los marcadores adicionales que encuentre.
- El diseño visual de la página, dentro del boceto y las guías antislop de la UI.
- Los nombres internos del módulo Python, siguiendo `module-guideline.md`.
