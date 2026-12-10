# Formatos del SIG (SST)

Los formatos de inspección del procedimiento **P.26 Gestión de inspecciones** del SIG, que antes
vivían en Excel, se diligencian en la intranet, sobre todo desde el celular. Cada inspección
guarda el consecutivo del SIG del formato, su versión, quién la registró y cuándo. Una
inspección se descarga escrita sobre su Excel original, y el histórico en Excel se carga a la
plataforma.

- Área: **SST** (Seguridad y Salud en el Trabajo, slug `sst`). La migración `0114_sig_formats`
  la crea si no existe, con sus roles «Líder de área» (`*`) e «Inspector» (`formatos: manage`).
- API: `/api/v1/formats`.
- Módulo: `app/modules/sig_formats`.

## Formatos sembrados

| Código | Slug | Menú | Versión | Cómo se registra |
| --- | --- | --- | --- | --- |
| P.26.F.01 | `extintores` | Extintores | 03 (2026-09-09) | una por recorrido: una fila por extintor |
| P.26.F.02 | `botiquin-camilla` | Botiquín y camilla | 02 (2025-06-06) | una por botiquín |
| P.26.F.03 | `epp` | EPP | 03 (2026-07-21) | una por área: una fila por persona |
| P.26.F.04 | `instalaciones-equipos` | Instalaciones y equipos | 02 (2025-08-20) | una por **semana** del mes y sede |
| P.26.F.05 | `preoperacional-montacargas` | Preoperacional montacargas | 3 (2025-06-06) | una por **equipo, día y turno** |
| P.26.F.06 | `seguridad-general` | Seguridad general | 02 (2025-06-06) | una por área o sección |
| P.26.F.07 | `techos-estructura` | Techos y estructura | 02 (2025-08-20) | una por sede |

En el menú se ven como **Formatos › Inspecciones › Extintores**: proceso (`process_code`,
`process_name`), categoría (`category`, `category_label`) y nombre corto (`short_name`). El código
del SIG (`P.26.F.01`) y su versión se muestran dentro de cada formato.

F.04 y F.05 eran planillas de un periodo (semanas 1 a 5 del mes; siete días por dos turnos). En
la plataforma cada pasada es un registro, que es lo ágil desde el celular. La carga del Excel
histórico parte la planilla en esos registros.

## Definición de un formato

Cada versión es un JSON en `app/modules/sig_formats/definitions/<código>_v<versión>.json`. La
migración lo siembra en `sig_format_versions.definition`. **Un archivo publicado no cambia**: una
versión nueva del SIG es un archivo nuevo más una migración que la marca vigente. Cada inspección
conserva la versión con la que se llenó.

```jsonc
{
  "code": "P.26.F.07", "version": "02", "issued_on": "2025-08-20",
  "title": "Inspección techos y estructura",
  "instructions": "…", "notes": ["FM: fecha en que…"],
  "scales": {                       // respuestas de una elección y su tono
    "c_nc_na": [
      {"value": "C", "label": "Cumple", "tone": "ok"},
      {"value": "NC", "label": "No cumple", "tone": "bad"},
      {"value": "NA", "label": "No aplica", "tone": "na"}
    ]
  },
  "header": [                       // campos de la cabecera
    {"key": "sede", "label": "Sede", "type": "site", "required": true}
  ],
  "sections": [
    {"key": "techos", "title": "1. Techos", "kind": "checklist", "scale": "c_nc_na",
     "answer_label": "…", "required": true,
     "item_fields": [{"key": "observacion", "label": "Observaciones", "type": "text"}],
     "items": [{"key": "1_1", "number": "1.1", "label": "…", "hint": "…"}]},
    {"key": "personal", "kind": "table", "row_label": "Persona", "min_rows": 1, "max_rows": 60,
     "columns": [{"key": "nombre", "type": "text"}, {"key": "gafas_cortes", "type": "choice",
                  "scale": "si_no_na", "group": "Gafas de seguridad"}]},
    {"key": "cierre", "kind": "fields", "fields": [{"key": "…", "type": "textarea"}]}
  ],
  "subject": ["sede"]               // lo que identifica la inspección en las listas
}
```

- Tipos de campo: `text` (500), `textarea` (4000), `date` (`AAAA-MM-DD`), `month` (`AAAA-MM`),
  `number`, `select` (`options`), `site` (la sede, del catálogo de sedes, `GET /formats/sites`)
  y `choice` (una escala).
- `checklist`: ítems fijos que se responden con la escala de la sección. Un ítem con
  `"type": "number"` pide un número (el horómetro del F.05). `item_fields` son campos extra por
  ítem: observación, acción de mejora, FM, DM, vigencia.
- `table`: filas que agrega quien inspecciona (un extintor o una persona por fila). `group`
  agrupa columnas bajo un encabezado (Cilindro, Gafas de seguridad…).
- `fields`: texto libre (las observaciones generales del F.06).
- **Cumplimiento** (`score`): las respuestas `ok` sobre `ok + bad`, en porcentaje; `na` no
  cuenta. Es el «porcentaje obtenido» del F.04 y del F.07, y se calcula en todos los formatos.
  `bad_count` es el número de hallazgos.

## Respuestas de una inspección

```jsonc
POST /formats/techos-estructura/inspections
{
  "inspected_on": "2026-12-10",
  "inspector_name": "Ana Gómez",            // opcional; por defecto, quien registra
  "observations": "…",                      // opcional
  "header": {"sede": "Bogotá", "verificado_por": "…", "mes": "2026-12"},
  "sections": {
    "techos": {"1_1": {"value": "C"}, "1_2": {"value": "NC", "observacion": "Hongos"}},
    "personal": [{"nombre": "…", "identificacion": "…", "gafas_cortes": "SI"}],
    "cierre": {"observaciones_generales": "…"}
  }
}
```

La API valida contra la definición. Responde 422 con todos los problemas juntos cuando falta algo
obligatorio, sobra una clave o un valor no es de su tipo. Una elección acepta el valor o la
etiqueta de la escala, sin importar mayúsculas ni tildes (`"no cumple"` → `NC`). La fecha no
puede ser futura.

## Endpoints

Todos piden `read` de `formatos` o de `gestion-formatos`, salvo `GET /formats/permissions`, que
responde `false` en vez de 403.

| Método y ruta | Quién | Qué |
| --- | --- | --- |
| `GET /formats/permissions` | cualquiera | `{can_read, can_register, can_manage}` |
| `GET /formats` | read | el menú: formatos activos con versión vigente, `inspections`, `last_inspected_on`, `can_import` |
| `GET /formats/sites` | read | sedes activas para el campo `site` |
| `GET /formats/{slug}` | read | el formato (slug o código) con `definition` vigente y `versions` |
| `GET /formats/{slug}/template?version=` | read | el Excel original vacío (`.xlsx`) |
| `PUT /formats/{slug}/template?version=` | gestión | guarda el Excel original de la versión en el gestor documental (multipart `file`) |
| `GET /formats/{slug}/inspections` | read | inspecciones del formato. Filtros: `date_from`, `date_to`, `site`, `q`, `source` (`app`, `importacion`), `include_void`, `only_with_findings`, `page`, `size` |
| `POST /formats/{slug}/inspections` | registrar | registra con la versión vigente → 201 con el consecutivo |
| `GET /formats/inspections` | read | inspecciones de todos los formatos, con los mismos filtros |
| `GET /formats/inspections/{id}` | read | la inspección con `header`, `sections`, `file_list`, `format`, la `definition` de **su** versión y `can_attach` |
| `GET /formats/inspections/{id}/workbook` | read | la inspección escrita sobre su Excel original |
| `POST /formats/inspections/{id}/void` | gestión | anula con `{reason}` |
| `POST /formats/inspections/{id}/files` | quien la registró o gestión | adjunta un soporte (multipart `file`: foto, hoja firmada) |
| `GET /formats/inspections/{id}/files/{document_id}/link?inline=` | read | enlace temporal al archivo |
| `DELETE /formats/inspections/{id}/files/{document_id}` | gestión | quita un soporte (el Excel histórico no se quita) |
| `POST /formats/{slug}/imports/preview` | gestión | lee un Excel histórico sin guardar (multipart `file`, `fallback_date` opcional) |
| `POST /formats/{slug}/imports` | gestión | carga las inspecciones del Excel → 201 |
| `GET /formats/{slug}/imports` | gestión | las cargas del formato |

## Reglas

- **Una inspección no se edita.** Lo registrado queda con quién (`registered_by_*`) y cuándo
  (`registered_at`). Si una está mal, gestión la anula con motivo y se registra de nuevo. Una
  inspección anulada se sigue viendo con `include_void`, pero no cuenta en las cifras.
- **Consecutivo por formato**: `P.26.F.07-00012`, asignado al guardar. En una carga histórica,
  la fecha más antigua toma el número más bajo.
- **Gestor documental**: todo archivo queda en el área SST (`SIG_FORMATS_AREA_SLUG`), en una
  carpeta por formato («P.26.F.01 Inspección extintores») que se crea la primera vez, con las
  etiquetas del código, el consecutivo, «formato original» o «histórico». Quien registra desde
  otra área no necesita ser miembro de SST para adjuntar.
- **Excel original**: la API trae el original de cada versión (`sig_formats/templates`). Si
  gestión carga otro, ese queda en el gestor documental y se usa para descargar y exportar.

## Carga del histórico

Cada formato tiene un vínculo con su hoja (`infrastructure/workbook.py`). Busca cada etiqueta en
la celda de la plantilla publicada y, si no la encuentra ahí, en toda la hoja. Reconoce cada
ítem por su número (`1.10`) o por un parecido de su texto. Así, un Excel de una versión anterior,
con una fila de más o una etiqueta movida, también se lee.

- Un libro puede tener varias hojas del formato: se leen todas las visibles que llevan el código
  o el título del formato. Las demás se reportan.
- F.04: una inspección por semana con respuestas. La fecha es el día 1, 8, 15, 22 o 29 del mes
  de «DEL MES DE». Las observaciones de un ítem van a las semanas en que estuvo mal o, si no, a
  la última que lo calificó.
- F.05: una inspección por día y turno con respuestas. La fecha sale de «Semana de» y la
  columna del día. «APLICA: NO» marca el ítem como NA.
- Marcas: una X, «SI», «1» o similar marca una casilla. `B`, `M`, `NC`, `NA`, `N/A`, `0` y `1`
  se convierten a la escala.
- Lo que falte en el archivo no se exige: se carga lo que tiene, y los tipos sí se validan. Una
  inspección sin fecha legible se omite, salvo que se envíe `fallback_date`. El mismo archivo no
  se carga dos veces en un formato (checksum).
- El archivo queda en el gestor documental, enlazado a cada inspección como `original`.
  `source` es `importacion`, `registered_by_*` es quien cargó y `inspector_name` es quien
  inspeccionó según el archivo («No registrado en el archivo» si no lo dice).

## Pendientes

- Firma: el archivo tenía una casilla de firma. Hoy la firma es la metadata de quien registra.
  Una firma dibujada en el celular sería un adjunto.
- Al exportar, los F.01 y F.03 con más filas de las que caben en la hoja llevan el resto en una
  hoja «Continuación».
- Al guardar, openpyxl no conserva las listas desplegables de Excel (validaciones extendidas).
