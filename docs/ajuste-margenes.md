# Ajuste de márgenes (`/api/v1/margin-rules`)

Módulo `ajuste-margenes` (BI por defecto), desde 2026-12-17. Las reglas en lenguaje de negocio
están en [`docs/reglas/ajuste-margenes.md`](reglas/ajuste-margenes.md).

## Qué hace

- `supplier_margins`: un margen por canal (Food Service, Mayoristas, Masivo Food, Market
  Apartadó) por proveedor comercial (`products.commercial_supplier_code`).
- `margin_exceptions`: reemplazan el margen del proveedor en Food Service, Mayoristas o Masivo
  Food, por referencia (con proveedor), grupo, subcategoría o categoría (con o sin proveedor),
  para un canal o para todos.
- El motor (`app/modules/margin_rules/domain/engine.py`) resuelve cada producto y escribe el
  resultado en `products.margin_list`, `margin_wholesale`, `margin_mass_food` y `margin_market`,
  con `margin_source = "regla"` y `margin_rules` (la regla de cada columna). Los módulos que leen
  el margen no cambian.
- Prioridad: referencia > del proveedor (grupo > subcategoría > categoría) > general (grupo >
  subcategoría > categoría) > proveedor; en cada paso el canal le gana a «Todos». Sin margen del
  proveedor, el producto queda sin margen.
- Recalcula tras cada cambio del módulo y al terminar la copia de productos del DWH
  (`MasterSyncService`, solo con `apply` y filas leídas).
- `margin_rule_changes`: historial de proveedores, excepciones y recálculos.

## Endpoints

| Método | Ruta | Permiso | Qué hace |
| --- | --- | --- | --- |
| GET | `/permissions` | abierto | `can_read`, `can_manage` |
| GET | `` | read | proveedores, excepciones activas, sin configurar, últimos 50 cambios |
| GET | `/options?scope=&supplier_code=` | read | valores de categoría, subcategoría, grupo o referencias |
| PUT | `/suppliers/{code}` | manage | márgenes del proveedor (fracción o puntos; vacío o 0 lo borra) |
| GET | `/suppliers/template` | read | plantilla .xlsx (hoja «Margen Proveedor») |
| POST | `/suppliers/import?apply=` | manage | carga la plantilla o el libro del área; simula sin `apply` |
| POST | `/exceptions` | manage | crea una excepción (409 si ya hay una igual activa) |
| POST | `/exceptions/skus?apply=` | manage | una condición (canal y margen) para muchas referencias de un proveedor, hasta 1.000: crea o actualiza una excepción por referencia. Simula sin `apply`; `rejected` trae las que quedan por fuera |
| PUT | `/exceptions/{id}` | manage | cambia una excepción |
| DELETE | `/exceptions/{id}` | manage | la desactiva (queda en el historial) |
| POST | `/activate` | manage | enciende las reglas y recalcula (antes no se escribe ningún producto) |
| POST | `/recompute` | manage | recalcula ya |

Toda escritura responde `recompute: {products, changed, without_supplier, applied}`. Mientras
`overview.is_live` sea `false`, `applied` es `false` y `changed` dice cuántos cambiarían.

## Puesta en marcha

1. Desplegar (0133 copia los márgenes vigentes a `product_margins_before_0133`; las reglas
   quedan apagadas en `margin_rule_state`).
2. `POST /suppliers/import` con el libro Maestro Margen: simular, revisar, aplicar.
3. Crear las excepciones.
4. `POST /activate`. El antes y el después salen de cruzar `products` con
   `product_margins_before_0133`. El downgrade de 0133 restaura los márgenes desde esa copia.

## Maestro de productos

- Los márgenes por canal son de solo lectura: `PATCH /commercial/products/{sku}` y
  `PUT /commercial/products/{sku}/margins` aceptan el valor actual (lo ignoran) y rechazan otro
  (422). La carga de márgenes ignora esas columnas y avisa una vez si traían otro valor.
- `ProductResponse.margin_rules` dice la regla de cada canal.
