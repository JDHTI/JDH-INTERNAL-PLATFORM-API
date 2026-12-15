# Reglas de negocio

Módulo `reglas-negocio` (BI, solo lectura, 2026-12-15). Muestra en la plataforma cada regla de
negocio de los módulos de BI: qué hace, dónde aplica, cómo se calcula y sus excepciones.

Los documentos viven en [`docs/reglas/`](reglas/) y cambian con el código, en el mismo PR. Diseño:
[`superpowers/specs/2026-12-15-reglas-negocio-bi-design.md`](superpowers/specs/2026-12-15-reglas-negocio-bi-design.md).

## Endpoints

Todos piden `read` sobre `reglas-negocio`.

- `GET /api/v1/business-rules` devuelve los documentos ordenados por `orden` y luego por título:
  `[{slug, titulo, resumen, modulos, reglas: [{id, titulo}]}]`.
- `GET /api/v1/business-rules/{slug}` devuelve un documento con
  `{…, markdown, valores_vigentes}`.
  - `markdown` llega sin el encabezado y con los valores de Ajuste de criterios en lugar de los
    marcadores.
  - `valores_vigentes` es `false` cuando no se pudieron leer y se muestran los valores por
    defecto, cada uno con «(valor por defecto)».
  - Un slug que no existe responde 404.

Los documentos se leen una vez por proceso (`FolderDocuments`). El `Dockerfile` copia
`docs/reglas` a la imagen, y `.dockerignore` la vuelve a incluir.

## Formato de un documento

```markdown
---
titulo: Validador de pedidos
resumen: Cuándo un pedido retenido se libera y cómo se recompone su margen.
modulos: [validador-pedidos]
orden: 70
---

Introducción corta (opcional).

## Título de la regla {#id-de-la-regla}

- **Qué hace:** …
- **Dónde aplica:** Módulo › pantalla.
- **Cálculo:**
  ```formula
  margen = 1 − costo / precio
  ```
- **Excepciones:** …
- **Parámetro:** {{parametro:umbral_variacion_listas}} (Ajuste de criterios).
- **Ejemplo:** …
- **Pendiente:** lo que BI decidió y el código aún no hace.
- **Desde:** 2026-12-14. Decisión de BI: …
```

- **Campos.** `Qué hace`, `Dónde aplica` y `Desde` son obligatorios; los demás se escriben solo
  si aplican.
  - Si la fecha no está registrada, `Desde` dice «Sin fecha registrada».
  - Si el código hace algo distinto de lo que BI decidió, la regla describe el código y la
    diferencia va en `Pendiente`.
- **Id de la regla.** Minúsculas y guiones, único en todos los documentos.
- **Enlaces.** A otra regla se enlaza con `[texto](otro-documento.md#id)`.
- **Marcadores.** Muestran el valor vigente de Ajuste de criterios:
  - `{{parametro:<clave>}}`, uno por cada parámetro;
  - `{{proveedores_liquidacion_completa}}`;
  - `{{sucursales_proveedor}}`.
- **Prohibido.** El texto es para BI, así que no lleva rutas de la API, nombres de tablas,
  columnas o funciones entre comillas invertidas, ni números de PR.

`tests/modules/business_rules/test_content.py` valida todos los documentos de la carpeta. Un
documento mal formado no pasa la CI.
