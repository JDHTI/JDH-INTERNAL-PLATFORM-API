# Contrato: filtros por encabezado de columna en los maestros generales

- Slug: `masters-header-filters`. Rama en los dos repos: `feat/masters-header-filters`, desde `origin/master`.
- Aprobado por el dueño el 2026-12-21: los cuatro maestros en una sola entrega, commits independientes, un PR por repo y un solo changelog (junto con los labels de UI #277).
- Base: los análisis de la API y de la UI del 2026-12-21.

## 1. Qué resuelve y qué queda fuera

**Resuelve.** En los maestros generales el buscador general busca en varias columnas a la vez. En productos, los dígitos de una referencia coinciden con gramajes en las descripciones (`1000` trae 1 SKU y 760 descripciones) y el resultado confunde. Con este cambio:

- cada columna de identificación o de nombre se filtra desde su encabezado, con un modo fijo por columna;
- el buscador general de la pantalla pasa a ser el filtro de la columna de referencia de cada maestro (SKU, NIT o código).

**Queda fuera** (no lo implementes):

- cambiar el significado o el orden de `q`, `nit`, `brand` o `business_group` en la API: los usan el cotizador, los selectores compartidos, `branch-select` y PQRSF;
- marca, fabricante y grupo como filtros de texto;
- dropdowns nuevos para listas cerradas (ciudad, departamento, clase, tipo, condición de pago, subcategoría, línea);
- las vistas de Productos (Cambios de precio, Histórico de alzas, Análisis) y cualquier otro módulo;
- guardar los filtros en la URL, encabezado sticky, fichas de filtros activos y la opción «Filtrar» en `sort-header.tsx`;
- migraciones e índices nuevos.

## 2. API

Los cuatro listados viven en `app/modules/commercial_masters`. Solo se agregan parámetros de consulta. La respuesta no cambia: `{items, total, page, size}`. No es un cambio que rompa nada.

### Reglas comunes de los parámetros nuevos

- Tipo `str | None`. Largo máximo 100; `nit_prefix`, máximo 20, como el `nit` que ya existe. Si se pasa del máximo responde 422, igual que los parámetros actuales.
- Se limpian como `q` (recortar y colapsar espacios). Vacío o solo espacios es «sin filtro». Los comodines `%` y `_` se escapan.
- Se combinan con Y entre sí y con todo lo demás que venga en la petición (`q`, `is_active`, dropdowns, booleanos). No hay O entre columnas.
- Ninguno distingue mayúsculas.
- Los permisos no cambian.

### Modos

| Modo | Significado |
|---|---|
| `prefix` | El valor de la columna empieza por el texto. |
| `words` | Cada palabra del texto está contenida en la columna, en cualquier orden y sin importar tildes ni ñ. Es el mismo criterio que hoy usa `salesperson` en clientes. |

`nit_prefix` normaliza el texto igual que hoy lo hace `q` en clientes cuando solo trae dígitos: quita puntos y el dígito de verificación separado por guion.

### Orden

Cuando viene un filtro de código (`sku`, `code` o `nit_prefix`), las filas cuya columna es igual al texto van primero. Después sigue el orden actual de cada listado. Sin esos filtros, el orden no cambia.

### Parámetros por endpoint

| Endpoint | Parámetro | Columna | Modo | Notas |
|---|---|---|---|---|
| `GET /api/v1/commercial/products` | `sku` | `sku` | `prefix`, exacto primero | Es la referencia. |
| | `description` | `description` | `words` | |
| | `supplier_sku` | `supplier_sku` | `prefix` | No es único y mezcla letras y dígitos. |
| | `barcode` | `main_barcode` | `prefix` | Un EAN completo devuelve una fila. |
| `GET /api/v1/commercial/customers` | `nit_prefix` | `nit` | `prefix` normalizado, exacto primero | `nit` (igual) queda como está. |
| | `legal_name` | `legal_name` | `words` | |
| | `branch_name` | `branch_name` | `words` | |
| | `establishment_name` | `establishment_name` | `words` | Hoy no se puede buscar. |
| | `salesperson` | (ya existe) | `words` | Sin cambios. |
| `GET /api/v1/commercial/suppliers` | `code` | `code` | `prefix`, exacto primero | |
| | `name` | `name` | `words` | |
| | `nit_prefix` | NIT del proveedor (`commercial_supplier_nits.nit`) | `prefix` normalizado | Con EXISTS sobre la tabla relacionada. |
| `GET /api/v1/commercial/legal-suppliers` | `nit_prefix` | `nit` | `prefix` normalizado, exacto primero | `nit` (igual) queda como está. |
| | `legal_name` | `legal_name` | `words` | |

### Decisiones durante la implementación (2026-12-21)

- `nit_prefix` sin dígitos (por ejemplo «abc») no es un NIT: devuelve cero filas, no se ignora.
- En proveedores comerciales, `nit_prefix` también pone primero al proveedor con ese NIT exacto
  (regla general de Orden). Si viene junto con `code`, va primero el código exacto.
- `GET /commercial/suppliers` ahora trae `nits` en cada proveedor del listado: antes solo los
  traía el detalle (`/suppliers/{code}`) y la columna NIT salía vacía. La forma de la respuesta no
  cambia. Se leen en una sola consulta para los proveedores de la página, en el mismo orden que el
  detalle: el principal primero, después por productos vinculados.

### Implementación esperada en la API

- Un solo helper reutilizable para las condiciones de texto (modo `prefix` y `words`, con el escape y el plegado de tildes), fuera del dominio de `commercial_masters`, para poder replicarlo en otros módulos. El criterio de palabras que hoy está duplicado en `list_customers` pasa a usar ese helper sin cambiar su resultado.
- Los parámetros van explícitos y tipados en el router, para que salgan en OpenAPI.
- Pruebas del helper y de cada listado, incluido el orden «exacto primero» y que `q`, `nit` y `brand` se comportan igual que antes.
- Documentación: `docs/` del módulo y `README.md` si listan los parámetros.

## 3. Tipos TypeScript

```ts
export type HeaderFilterMode = "prefix" | "words";

export type ProductColumnFilters = {
  sku?: string;
  description?: string;
  supplier_sku?: string;
  barcode?: string;
};

export type CustomerColumnFilters = {
  nit_prefix?: string;
  legal_name?: string;
  branch_name?: string;
  establishment_name?: string;
  salesperson?: string;
};

export type CommercialSupplierColumnFilters = {
  code?: string;
  name?: string;
  nit_prefix?: string;
};

export type LegalSupplierColumnFilters = {
  nit_prefix?: string;
  legal_name?: string;
};

// En MasterColumn (config/masters.config.ts):
//   filter?: { param: string; mode: HeaderFilterMode };
```

## 4. Columnas filtrables y buscador por maestro (UI)

| Maestro | Columna (encabezado) | Parámetro | Modo | ¿Es la referencia del buscador? |
|---|---|---|---|---|
| Productos | SKU | `sku` | `prefix` | Sí. Label del buscador: «Referencia». |
| Productos | Descripción | `description` | `words` | |
| Productos | SKU del proveedor | `supplier_sku` | `prefix` | |
| Productos | Código de barras | `barcode` | `prefix` | |
| Clientes | NIT | `nit_prefix` | `prefix` | Sí. Label: «NIT». |
| Clientes | Razón social | `legal_name` | `words` | |
| Clientes | Nombre de sucursal | `branch_name` | `words` | |
| Clientes | Establecimiento | `establishment_name` | `words` | |
| Clientes | Vendedor | `salesperson` | `words` | |
| Proveedores comerciales | Código | `code` | `prefix` | Sí. Label: «Código». |
| Proveedores comerciales | Nombre | `name` | `words` | |
| Proveedores comerciales | NIT | `nit_prefix` | `prefix` | |
| Proveedores legales | NIT | `nit_prefix` | `prefix` | Sí. Label: «NIT». |
| Proveedores legales | Razón social | `legal_name` | `words` | |

## 5. Criterios de aceptación de la UI

El dueño no quiere inputs con label nuevos dentro del diseño: el encabezado de la tabla es el que se vuelve accionable, sin dañar la identidad visual.

1. **Reposo.** Las columnas filtrables muestran su nombre como hoy, con una lupa pequeña. Las demás no cambian.
2. **Activar.** Con clic, o con Tab y Enter, la celda del encabezado se vuelve un campo de texto en el mismo lugar y con el mismo alto. Al abrir toma un ancho fijo: la grilla no se mueve mientras se escribe. El nombre de la columna sigue visible dentro del campo y el modo se lee («empieza por» o «contiene»).
3. **Escribir.** La tabla consulta 350 ms después de la última tecla y vuelve a la página 1. Enter consulta de inmediato. Los filtros `words` no se envían con menos de 2 caracteres.
4. **Salir.** Tab pasa al siguiente encabezado filtrable; Escape o clic fuera cierran el campo. El valor se conserva.
5. **Filtro activo.** El encabezado muestra nombre y valor (`SKU: 1234`) con una ✕. El estado se lee como texto, no solo por color. Clic en el valor vuelve a abrir el campo.
6. **Limpiar.** La ✕ quita ese filtro. «Limpiar filtros» quita todos, incluidos los de encabezado.
7. **Buscador general.** En cada maestro es el mismo filtro que la columna de referencia (tabla de la sección 4): escribir en uno se refleja en el otro y la ✕ de cualquiera lo limpia. La pantalla del maestro deja de enviar `q`. El label y el placeholder dicen lo que busca de verdad.
8. **Clientes.** Se quita el cuadro aparte «Vendedor»; el vendedor se filtra desde su columna.
9. **Sin resultados.** El encabezado se queda en pantalla. El mensaje de vacío va dentro de la tabla, dice qué se está filtrando («Ningún producto con SKU que empiece por 1234») y ofrece «Limpiar filtros». Quien escribe no pierde el foco ni el texto.
10. **Accesibilidad.** Encabezado en reposo como botón con nombre («Filtrar por SKU»), campo con nombre accesible que incluye el modo, ✕ como botón («Quitar el filtro de SKU»), total de registros anunciado al terminar la consulta, `<th scope="col">` conservado y foco visible. Todo se puede hacer solo con teclado.
11. **Temas y móvil.** Funciona en tema claro y oscuro con los tokens que ya existen; si hace falta un par de color nuevo, se mide y se anota en DESIGN.md §3.5. En móvil funciona con el scroll horizontal actual y el encabezado es un objetivo táctil cómodo.
12. **Textos.** Todos salen de `src/features/commercial-masters/config/filter-texts.ts`.
13. **Reutilizable.** La celda de encabezado accionable es un componente compartido (`src/shared/components/`), configurable por columna con `filter: { param, mode }`. DESIGN.md §7.3 describe la gramática del encabezado filtrable.

## 6. Migraciones, permisos y estados

- Migraciones: ninguna. Debe seguir habiendo una sola cabeza de alembic.
- Permisos: sin cambios.
- Estados: no aplica.

## 7. Orden de despliegue

Primero la API y después la UI. Si la UI sale antes, los parámetros nuevos se ignoran y la tabla no filtra. El PR de la UI depende del PR de la API y se mergea después.

## 8. Commits

Commits independientes, un PR por repo.

- API: el contrato en `docs/contracts/masters-header-filters.md`; el helper de texto con sus pruebas; y un commit por maestro (productos, clientes, proveedores comerciales, proveedores legales).
- UI: el componente de encabezado accionable con el vacío dentro de la tabla y DESIGN.md; y un commit por maestro.

## 9. Riesgos conocidos

- No se verificó si `pg_trgm` está instalado en producción. Con 28 mil, 22 mil y 74 mil filas el recorrido completo es aceptable.
- El plegado de tildes no usa índices. El caso más caro es clientes con varias palabras en varias columnas a la vez.
- Un lector de pantalla puede anunciar de más un campo dentro de `<th>`: hay que probarlo.
