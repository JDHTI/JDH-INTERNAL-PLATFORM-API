# Ajuste de criterios (BI)

Antes «Ajuste de costos»; desde el 2026-12-09 se llama «Ajuste de criterios» porque irá sumando
más reglas. La clave sigue siendo `ajuste-costos`, así que los permisos dados no cambian.
Abastecimiento tiene su propio «Ajuste de criterios» (clave `configuracion-costos`, ver
[costos.md](costos.md#ajuste-de-criterios-2026-12-09)).

Las reglas de costo del cotizador, en un solo lugar y editables por BI sin desplegar
(2026-11-25). El módulo nace con dos tipos de regla y se puede ampliar con otras reglas de
negocio.

- **Módulo del catálogo:** `ajuste-costos`, activo por defecto en `bi`. Un administrador lo
  activa en otras áreas desde el panel.
  - `read`: ve los parámetros, las reglas y su historial.
  - `manage`: los cambia.
- **API:** `app/modules/cost_settings`, prefijo `/api/v1/cost-settings`.
- **Migración:** `0092_cost_settings`. Tablas:
  - `cost_parameters`: valores fijados por BI;
  - `supplier_branch_rules`: sucursal del proveedor por C.O.;
  - `cost_settings_changes`: historial.
- **Quién lo usa:**
  - el cotizador, Actualización de listas y Listas principales (costo, umbral y rangos);
  - el costo de los apoyos (factor y sucursal);
  - la página de Reglas del cotizador (muestra el factor vigente);
  - los comunicados de alzas (Costos y el análisis del acumulado), que pueden sumar el
    incremento de Generales a sus precios (2026-12-09).
- **Tablas compartidas (2026-12-09):** «Ajuste de criterios» (Abastecimiento) guarda su
  umbral de novedad en las mismas tablas, con su propia entidad de historial
  (`parametro_costos`). Esta pantalla no lo muestra: su historial solo trae `parametro` y
  `regla_sucursal`. Ver [costos.md](costos.md#ajuste-de-criterios-2026-12-09).
- **Fuera de alcance por ahora:**
  - la liquidación de apoyos;
  - el validador de pedidos, que tiene su propio umbral (`ORDER_VALIDATION_MAX_POINTS_BELOW_TARGET`);
  - la carga de alzas a SIESA del módulo de costos.

## Parámetros

| Clave | Qué es | Por defecto | Rango |
| --- | --- | --- | --- |
| `incremento_costo_generales` | Incremento sobre el costo de las listas Generales (fracción: 0,004 = 0,4 % más; 0 = costo estándar) | 0,004 | 0 a 0,1 |
| `incremento_costo_market` | Ídem, Market | 0,004 | 0 a 0,1 |
| `incremento_costo_mayoristas` | Ídem, Mayoristas (también las listas Salsamentarias 10X, 10R y 10S) y los clientes con margen Mayoristas | 0 (costo estándar) | 0 a 0,1 |

- **Incremento en vez de factor (2026-11-27):** antes eran factores (1,004) con mínimo 1, así
  que no se podía dejar el costo estándar escribiendo 0. Ahora cada familia lleva un incremento:
  0 es el costo estándar. El cotizador sigue aplicando un factor de 1 + incremento.
  - Las claves viejas (`factor_costo_*`) responden 422.
  - Un valor guardado con ellas se ignora. En producción no había ninguno.
- **Clientes con margen Mayoristas (2026-11-27):** se costean como Mayoristas sea cual sea su
  lista, tanto en el maestro de apoyos como en las cotizaciones de cliente
  (`pricing.customer_family`).
  - Antes, un cliente mayorista con la lista 1 o una lista General llevaba el 0,4 % de las
    Generales. En producción eran 1.305 apoyos con la lista 1, más 60 en MDE1/MDE3 y 16 en URA6.
  - Las actualizaciones de lista siguen con la familia de su lista.
| `umbral_negociacion` | Puntos de margen bajo el objetivo que un precio puede bajar y pasar sin alerta (fracción: 0,01 = 1 punto) | `QUOTATIONS_MAX_POINTS_BELOW_TARGET` / 100 (1 punto) | 0 a 0,1 |
| `minimo_apoyado_proveedor` | Mínimo apoyado por proveedor (2026-12-10): el margen mínimo de un % Margen Garantizado que no trae el suyo (fracción: 0,13 = 13 %) | 0,13 | 0 a 0,5 |
| `umbral_variacion_listas` | Umbral de variación de listas (2026-12-11): variación mínima del precio actual para que una fila de Listas principales salga en «sube» o «baja» (fracción: 0,01 = 1 %) | 0,01 | 0 a 0,1 |

- **Mínimo apoyado por proveedor** (BI, 2026-12-10): fija el precio apoyado de un % Margen
  Garantizado sin «Margen mínimo garantizado proveedor» propio. Es su margen mínimo en
  cotización, liberación de pedidos y actualización de listas. El apoyo que trae su propio
  mínimo (puede ser negativo) usa el suyo.
  - Se lee en vivo, cacheado 30 s. Un cambio llega a todos los apoyos sin mínimo propio en la
    siguiente cotización, pedido o lista. Las cotizaciones guardadas no cambian hasta
    refrescarse, y los meses de liquidación cerrados tampoco.
  - Lo cambia quien gestiona este módulo (BI). Ver
    [apoyos-proveedores.md](apoyos-proveedores.md).
- **Umbral de variación de listas** (2026-12-11): en el tablero de Listas principales, una fila
  solo sube si el precio mínimo está al menos este porcentaje por encima del precio actual, y
  solo baja si el precio óptimo está al menos este porcentaje por debajo. Lo demás queda
  `estable`. Existía en el código desde el 2026-11-23 (1 %), pero no se aplicaba: BI tenía que
  actualizar referencias por 0,3 %. Se lee en vivo, sin reconstruir las listas. Ver
  [listas-principales.md](listas-principales.md).

- **Valor por defecto:** mientras BI no fija un valor, el parámetro toma su valor por defecto. Por
  eso la migración no cambia nada.
- **Sin Salsamentarias (2026-11-25):** el margen Salsamentarias salió del maestro el 2026-11-23 y el
  canal usa Mayoristas, así que su factor (`factor_costo_salsamentarias`) se quitó el mismo día en
  que nació el módulo. Sus listas de SIESA siguen vivas y se costean como Mayoristas. Un valor
  guardado con esa clave, si lo hubiera, se ignora.
- **Desde cuándo aplica un cambio:** en la siguiente cotización que se arme o se refresque. Las
  guardadas conservan sus precios y su umbral (`max_points_below_target`) hasta refrescarse.

## Sucursal del proveedor por C.O.

En SIESA un proveedor puede tener una lista de precios por sucursal
(`consumo.cotizaciones_proveedores.proveedor_sucursal_id`). El C.O. de la cotización
(`centro_operacion_id`) está vacío en toda la tabla, así que no dice a qué regional va cada lista.
Una regla lo define:

| Proveedor | Sucursal general | C.O. → sucursal | Por qué |
| --- | --- | --- | --- |
| Team Foods (860000006) | 001 | 001 → 002 | Lista de Antioquia desde el 2026-11-19: 4 referencias entre 3,4 y 3,9 % más baratas (aceites Fry) |
| Lactalis (800245795) | 001 | 003 → 003 | Centro. Antes estaba fijo en el código |

**Cómo elige la cotización, referencia por referencia:**
1. La de la sucursal del C.O. del plan.
2. Si no la tiene, la de la sucursal general.
3. Si tampoco, la mayor de las demás.

Luego, como siempre, gana la mayor entre los proveedores de la referencia y se compara con el
inventario y el alza pendiente.

**Cuándo aplica:**
- **Sin regla:** los demás proveedores siguen igual, con la mayor cotización vigente.
- **El C.O. del plan:** es el que factura; el de la lista, si la lista tiene bodegas propias
  (001, 1M y 10X son el 001; 003, 10U y 10S, el 003); o el C.O. donde se marcaron bodegas.
- **Nacional, la lista 1 y Market:** no tienen C.O., así que no aplica regla y toman la mayor.
- **Con varios C.O.:** cada uno se costea por su lado y la línea se queda con el más costoso, como
  siempre.
- **Desactivar una regla** (`is_active: false`) devuelve al proveedor a la mayor cotización.

**Cambio frente a antes en Lactalis:** en Centro, sus referencias sin cotización en la 003 se
quedaban sin costo de cotización. Ahora toman la de la 001.

**Detección:** los proveedores que cotizan en más de una sucursal eran 7 de 288 el 2026-11-25
(consulta del DWH). Solo Team Foods y Lactalis tienen una lista regional reciente. Distrilac,
Familia y Unilever tienen sucursales con cotizaciones viejas sin cerrar, Majestic tiene el mismo
precio en ambas y Centurion compra a una sola. No se configuraron.

## Historial

Cada cambio guarda la entidad (`parametro` o `regla_sucursal`), la clave o el NIT, el antes y el
después, la nota, quién y cuándo. Eliminar una regla también queda en el historial.

## Endpoints

| Método y ruta | Uso |
| --- | --- |
| `GET /permissions` | `can_read`, `can_manage`. Abierto: responde `false`, no 403 |
| `GET ""` | Parámetros vigentes (con su valor por defecto y si BI lo fijó), reglas y los últimos 50 cambios |
| `GET /changes?limit=` | Historial (hasta 200) |
| `PUT /parameters` `{values: {clave: valor}, note?}` | `manage`. Solo los que cambian; 422 si una clave no existe, un valor está fuera de rango o nada cambia |
| `POST /branch-rules` `{supplier_nit, supplier_name?, general_branch?: "001", center_branches: {co: sucursal}, is_active?, note?}` | `manage`. 409 si el proveedor ya tiene regla; 422 si un código no es válido o un C.O. apunta a la sucursal general |
| `PATCH /branch-rules/{id}` | `manage`. Solo las llaves enviadas; `is_active: false` la apaga |
| `DELETE /branch-rules/{id}` | `manage`. 204 |

## Redondeo del precio a un margen

Va en el mismo cambio del 2026-11-25, aunque no es un parámetro: un precio que sale de un margen
(óptimo, a un margen) se redondea siempre hacia arriba. Ver
[cotizador.md](cotizador.md#fórmulas).
