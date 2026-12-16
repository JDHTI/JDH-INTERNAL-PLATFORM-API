# Apoyos internos desde la cotización

Quien cotiza le pide a BI un **margen apoyado** o un **precio mínimo** para un cliente, sobre una
o varias referencias de un mismo proveedor. BI, o un aprobador designado, lo aprueba de forma
persistente o por única vez, o lo rechaza. Cada referencia aprobada se convierte en un apoyo del
maestro que el validador de pedidos ya aplica, sin cambiar su código.

Módulo `supplier_supports` (con un puerto hacia `quotations`). Migraciones `0062` y `0131`
(precio por referencia).

## Margen o precio por referencia (2026-12-16)

Cada referencia de la solicitud elige qué pide (`mode`); en una misma solicitud puede haber de
los dos.

- **`margen`** (por defecto, y el de toda solicitud anterior): `requested_margin_pct`. Al
  aprobarse crea un «Margen mínimo autorizado» (`margen_minimo`).
- **`precio`**: `requested_price`, por unidad de inventario y sin IVA. Al aprobarse crea un
  «Precio mínimo autorizado» (`precio_minimo`, `value_unit = unidad`), cuyo margen mínimo es
  `1 − costo ÷ precio`.
  - Desde la cotización, el margen que deja sobre el costo de la línea debe ser menor que el
    margen actual, es decir, el precio debe ser menor que el de lista. Si no, 422 «El precio
    pedido para X deja Y de margen: debe ser menor que su precio de lista».
  - Desde el panel no hay cotización ni costo: el precio no se compara y lo revisa quien
    aprueba.
  - Solo en una excepción JDH: una solicitud de margen proveedor (% Margen Garantizado) que trae
    un precio es 422 «Una solicitud de margen proveedor solo pide márgenes, no precios».
- **Al aprobar** se ajusta el valor según el modo de cada referencia: `approved_margin_pct` en
  una de margen, `approved_price` en una de precio. Mandar el otro es 422 («La referencia X pidió
  un precio: aprueba un precio»).

## Reglas

- **Margen menor que el actual** (BI, 2026-11-18): el margen pedido de cada referencia debe ser
  **menor** que su margen actual para el cliente. El margen actual es el margen óptimo del producto
  en la lista de margen del cliente: Market Apartadó, Masivo food, Mayoristas o Food service, el
  mismo objetivo del cotizador. Pedir igual o más es 422, y también si el producto no tiene margen
  en esa lista. Cada referencia guarda ese margen (`target_margin_pct`, migración `0070`).
- **Origen:**
  - **desde el cotizador**, en una referencia de una cotización de cliente (`kind = cotizacion`).
    Las actualizaciones de lista y las listas principales no lo ofrecen;
  - **desde el panel de solicitudes**, por **cliente (NIT) y referencia**, sin cotización
    (BI, 2026-11-18):
    - primero se consulta el margen actual
      (`GET /internal-support-requests/target-margins?customer_nit=&sku=`);
    - luego se pide uno menor (`POST /internal-support-requests`);
    - todas las referencias de una solicitud deben ser del mismo proveedor;
    - hay una solicitud pendiente por cliente y referencia;
    - el NIT acepta el dígito de verificación;
    - pide quien cotiza o quien pide apoyos JDH (`solicitudes-apoyos` en Comercial).
- **Alcance:** el NIT de la cotización y una o varias referencias del mismo proveedor que estén en
  ella. Nunca lista de precios, canal, regional ni unidad de negocio. Un cliente temporal (sin NIT
  de SIESA) no puede pedir.
- **Quién pide:** quien gestiona el `cotizador` (`can_request_support`), también un aprobador o
  un administrador (2026-11-19: el formulario sale a todo el que cotiza). **Nadie aprueba su
  propia solicitud**: es 403 y la decide otro aprobador. La respuesta trae `requested_by_id`
  para que la UI oculte «Aprobar». La UI elige una o varias referencias y hace un `POST` por
  proveedor.
- **Quién decide** (`can_review_internal`):
  - los gestores de `apoyos` en BI;
  - quien tenga `manage` sobre `aprobacion-apoyos-internos` en cualquier área. Es un permiso sin
    pantalla: viene encendido en BI y, para designar aprobadores en otra área, se enciende allí y
    se le da `manage` al rol;
  - los administradores.
- **Una solicitud pendiente por referencia y cotización:** repetirla es 409.
- **Decisión:**
  - `persistente`: vigencia `valid_from` (por defecto la fecha del pedido) a `valid_to` (vacía =
    indefinida).
  - `unica_vez`: vigencia de un solo día, la fecha del pedido (`requested_for`), aunque se apruebe
    después. La nota es obligatoria.
  - Rechazo: con motivo obligatorio.
  - Se puede ajustar el margen de cada referencia y dejar referencias sin aprobar (al menos una
    aprobada).

## Qué crea la aprobación

Por cada referencia aprobada, en la misma transacción, un apoyo con:

| Campo | Valor |
| --- | --- |
| `kind` / `calc_method` | `excepcion_margen` / `margen_minimo` (referencia de margen) o `precio_minimo` (de precio) |
| `min_margin_pct` = `supported_margin_pct` | el margen aprobado (referencia de margen) |
| `supplier_value`, `value_unit` | el precio aprobado por unidad, `unidad` (referencia de precio) |
| `customer_nit`, `product_sku`, proveedor | los de la solicitud |
| `valid_from`, `valid_to` | según la decisión |
| `program` | `Solicitud de apoyo interno #N` |
| `funding` | `jdh` |
| `authorized_by` | quien aprobó |
| `internal_request_id`, `last_origin` | la solicitud y `solicitud_interna` (trazabilidad) |

El validador de pedidos lo toma porque compara el margen del pedido contra `min_margin_pct`, con
alcance cliente × SKU × proveedor y vigente en la fecha del pedido. Se publica al DWH como
cualquier cambio del maestro. **Una carga masiva nunca lo empareja, ni lo cuenta como ausente ni lo
vence** (`expire_missing`), porque no viene en el archivo del proveedor.

## API (`/api/v1`)

Márgenes como fracciones (`"0.16"`) y fechas `YYYY-MM-DD`. Gate de lectura: `cotizador`, `apoyos`,
`aprobacion-apoyos-internos` o `solicitudes-apoyos`.

| Método y ruta | Uso |
| --- | --- |
| `GET /internal-support-requests/target-margins?customer_nit=&sku=&sku=` | El margen actual de cada referencia para el cliente: `{customer_nit, customer_name, items: [{sku, description, supplier_code, margin_field, margin_label, margin_pct}]}`. Las referencias desconocidas no vienen; 422 si el cliente no existe |
| `POST /internal-support-requests` | Pedir desde el panel: `{customer_nit, requested_for?, agreed_with, reason, items: [{sku, mode?, requested_margin_pct?, requested_price?}]}` (`mode` `margen` por defecto, o `precio` con `requested_price`). Sin cotización (`quotation_id` nulo). 422 si un margen no es menor que el actual o las referencias son de varios proveedores; 409 si una referencia ya está pendiente para ese cliente |
| `POST /quotations/{id}/support-requests` | Pedir: `{version, supplier_code, requested_for?, agreed_with, reason, items: [{sku, mode?, requested_margin_pct?, requested_price?}]}`. `requested_for` vacío = hoy (Bogotá). 409 si cambió la `version` de la cotización o una referencia ya está pendiente |
| `GET /internal-support-requests?mine&status&q&page&size` | `{items, total, page, size}`, las más nuevas primero. `mine=true`: las propias; sin `mine` solo los aprobadores. `q` busca por NIT, cliente, proveedor, solicitante, SKU o `#número` |
| `GET /internal-support-requests/{id}` | Una solicitud: su autor o un aprobador (404 para el resto) |
| `POST /internal-support-requests/{id}/approve` | `{version, decision, valid_from?, valid_to?, note?, items: [{sku, approved_margin_pct? \| approved_price?}]}` según el `mode` de la referencia. Las referencias que no vienen quedan sin aprobar |
| `POST /internal-support-requests/{id}/reject` | `{version, reason}` |

La solicitud guarda, por referencia, cómo estaba la línea al pedir: `cost`, `quoted_price` (precio
de la oferta), `margin_pct` (margen que deja, con los apoyos vigentes) y `min_margin_pct`. Además
`target_margin_pct` (el margen actual contra el que se comparó), `mode`, `requested_margin_pct`
(vacío en una de precio), `requested_price`, `approved_margin_pct`, `approved_price` y
`support_id` (el apoyo creado). Una solicitud del panel solo trae
descripción, unidad y `target_margin_pct`.

Además:

- `GET /quotations/permissions?kind=cotizacion` devuelve `can_request_support`.
- `GET /supplier-supports/permissions` devuelve `can_review_internal` y `can_request_internal`.
- Cada línea de una cotización de cliente trae `support_request: {id, status, decision,
  approved_margin_pct, approved_price} | null`, la solicitud más reciente de esa referencia en esa cotización.

Las solicitudes de ajuste JDH sobre un apoyo existente (`/supplier-support-requests`) siguen igual.
