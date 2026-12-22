# Seguimiento de ventas — diseño

Fecha: 2026-12-21 · Estado: aprobado por el usuario · Repos: API (`JDH-INTERNAL-PLATFORM-API`) y UI
(`JDH-INTERNAL-PLATFORM`).

## Intención

Presupuesto comercial dice cuánto vendió cada vendedor contra su presupuesto, pero no **qué** vendió.
Seguimiento de ventas es su extensión: el mismo mes, los mismos cortes y el mismo alcance, con el
detalle de la venta. Así cada vendedor, su coordinador, los directores y BI siguen el mes desde la
pantalla, sin pedir el Excel. Sirve para ver dónde está la venta y dónde se cayó contra el año
anterior, y cuántas referencias le llegan a cada cliente o de cada proveedor.

## Objetivos

1. **Avance contra el presupuesto.** Tarjetas con barras de progreso de venta, margen y clientes
   impactados, con la misma identidad visual de Presupuesto comercial.
2. **Desglose dinámico de toda la venta del mes.** Por defecto llega toda la venta del alcance de
   quien mira, y cada persona elige cómo clasificarla: **hasta 3 niveles, en el orden que quiera**,
   tomados de los campos de las vistas de venta, cliente, vendedor, proveedor y producto. Cualquier
   campo también sirve como filtro de varios valores.
3. **Medidas en cualquier combinación**, incluidos los conteos («# referencias por cliente», «#
   referencias de un proveedor que le vendo a un cliente»).
4. **Cortes del presupuesto, y cierre.** El informe usa los cortes de Presupuesto comercial. Cuando se
   cierra el mes del presupuesto, el informe de ese mes queda congelado; si se reabre, vuelve a vivo.

## No objetivos (por ahora)

- Descarga a Excel.
- Venta recompuesta con apoyos de proveedor: el margen es sin recomponer, como en el presupuesto.
- Rangos de varios meses o acumulados del año: un mes a la vez, el del presupuesto.
- Bodega como campo, porque multiplica el volumen copiado. Se puede agregar después.
- Lista de precios del cliente: se mide venta facturada, no precios (decisión del usuario).

## Anti-objetivos (lo que lo haría un fracaso aunque funcione)

- Que alguien vea venta, clientes o valores de filtro fuera de su alcance. Un vendedor no ve a otro
  vendedor ni los clientes de otro, ni siquiera en las opciones de un filtro.
- Que un mes cerrado cambie después del cierre.
- Que las cifras no cuadren con Presupuesto comercial: la venta total de un vendedor en el mes, el
  año anterior y el promedio deben ser las mismas del tablero del presupuesto.
- Que una consulta tarde tanto que el proxy la corte (30 s) o que dependa de que el DWH responda en
  ese momento.

## Restricciones

- **Venta** es la regla de JDH (skill `fuente-datos-jdh`): `sum(subtotal)` de `consumo.ventas` sin
  el SKU `NC530535` (comparación que respeta nulos), devoluciones incluidas. Es la misma consulta del
  presupuesto (`commercial_budget/infrastructure/dwh_source.py`).
- **Vendedor actual:** la venta es del vendedor actual del cliente (`customers.salesperson_code`),
  también en los cortes de comparación. En un mes cerrado manda la asignación congelada.
- **Alcance:** el mismo de Presupuesto comercial (`ScopeResolver`): BI, directores y líderes de área
  ven todo; un coordinador, su equipo; un vendedor, a sí mismo.
- El DWH es de solo lectura. El dato se copia con el job del presupuesto, nunca en la consulta.
- Una sola cabeza de Alembic; títulos de PR en inglés y cuerpos en español; sin firma de Claude.
- HAProxy corta a los 30 s.

## Enfoques considerados

1. **Consultar el DWH en vivo en cada clic.** No copia nada, pero son unas 900 mil líneas por consulta
   (un mes por cliente ya tarda 2–6 s en frío), depende del DWH al consultar y el cierre igual
   necesitaría guardarse.
2. **Copiar la venta detallada a la base de la plataforma (elegido).** El job diario del presupuesto
   copia además la venta por mes × cliente × referencia × C.O. Cada consulta agrupa en la plataforma.
   El cierre queda congelado porque un mes cerrado no se vuelve a copiar.
3. **Cubo en memoria del API.** Es rápido, pero cada proceso del API carga 150–300 MB, hay que
   refrescar todas las copias con el job y el cierre igual necesita la base. Descartado.

El usuario eligió la **2**.

## Diseño

### Datos

**Venta detallada.** Tabla nueva `sales_month_lines`, con una fila por `(period, customer_key, sku,
co)`:
- campos: `net` (subtotal), `cost`, `quantity` y `lines`;
- volumen: unas 150 mil filas al mes;
- carga: la escribe el mismo job que hoy copia `sales_month_customers`
  (`CommercialBudgetService.refresh`), con **los mismos meses**: el actual, el anterior si no está
  cerrado y los meses de historia que falten desde `COMMERCIAL_BUDGET_START_PERIOD − 12`, con el
  mismo límite por corrida;
- carga inicial: unos 24 meses (≈ 3,6 millones de filas);
- reglas de la copia: se reemplaza el mes completo; un SKU nulo se guarda como texto vacío; las
  sumas por cliente deben cuadrar con `sales_month_customers` del mismo mes;
- un mes que se copió para el presupuesto pero no tiene detalle cuenta como faltante para esta
  tabla.

**Dimensiones.** Salen de los maestros que la plataforma ya copia a diario y se leen al consultar
(valores de hoy):
- **Cliente** (`customers`): cliente (NIT y razón social), sucursal, canal, unidad de negocio, grupo
  empresarial, ciudad, departamento y zona logística.
- **Vendedor** (`sales_reps`): vendedor, equipo y regional. El vendedor sale de la asignación (ver
  Cierre).
- **Proveedor:** el proveedor comercial del producto (`products.commercial_supplier_code` y su nombre
  del maestro de proveedores comerciales).
- **Producto** (`products`): producto, categoría, subcategoría, línea, sublínea, grupo y marca.
- **Venta:** C.O. de la venta, que es el **C.O. de la bodega que despachó** y, si no tiene, el de la
  factura (`coalesce(bodega.co, ventas.co)`). Es la misma regla de Ventas y márgenes
  (`app/modules/sales/infrastructure/dwh_source.py`), así que las cifras por C.O. cuadran entre las
  dos pantallas (decisión del usuario).

Una referencia o un cliente que el maestro no tiene sale como «(sin dato)», nunca se descarta. La
venta sin vendedor sale como «Sin vendedor asignado», como en el presupuesto.

**Cierre.**
- Cuando Presupuesto comercial cierra un mes, se congela también la asignación cliente → vendedor de
  **todos los clientes que aparecen en los meses de sus cortes** (el mes, los 3 anteriores y el mismo
  mes del año anterior), en una tabla nueva (por ejemplo `sales_tracking_assignments(period,
  customer_key, salesperson_code)`).
- La foto actual del presupuesto (`sales_budget_snapshot_customers`) no alcanza, porque solo tiene
  los clientes con venta en el mes.
- Al reabrir el mes, se borra esa asignación.
- El cierre y el reabrir deben hacerlo en la misma transacción que el presupuesto.
- **Copia única:** la venta detallada de un mes se copia y luego solo se vuelve a copiar mientras el
  mes no esté cerrado (el actual y el anterior abierto). Un mes que falta se copia una vez por la
  carga de historia, aunque esté cerrado, junto con su venta por cliente (la del tablero cerrado es la
  foto), y después ya no cambia. Así «un mes cerrado no cambia» se
  cumple desde que existe su detalle.
- **Cerrar exige el detalle:** desde este módulo, cerrar un mes del presupuesto exige que estén
  copiados los detalles de sus 5 meses de cortes (el mes, los 3 anteriores y el del año anterior). Si
  falta alguno, el cierre lo dice y pide sincronizar, como hoy cuando falta la venta del mes.
- **Meses cerrados antes de lanzar el módulo:** no tienen asignación congelada de este módulo. Sus
  propios clientes toman el vendedor de la foto del presupuesto (`sales_budget_snapshot_customers`).
  Los clientes que solo aparecen en sus meses de comparación toman el vendedor de hoy, y la pantalla
  lo avisa en ese mes («comparaciones con la asignación de hoy»). La venta del mes por vendedor debe
  cuadrar con la foto del presupuesto; las comparaciones pueden diferir un poco (decisión del
  diseñador).
- Los valores de las dimensiones de cliente y producto no se congelan: se usan los de hoy (decisión
  del diseñador; ver «Lo que queda al constructor»).

### Cortes y medidas

Los cortes son los del presupuesto (`commercial_budget/domain/periods.py`):

| Medida | Definición |
| --- | --- |
| Venta | venta del mes |
| Venta AA | venta del mismo mes del año anterior |
| Variación % | venta / venta AA − 1 (vacía sin venta AA) |
| Margen | (venta − costo) / venta del mes, sin recomponer |
| Margen AA | lo mismo en el mes del año anterior |
| Promedio mes | venta de los 3 meses anteriores ÷ meses en que **esa fila** tuvo venta (≠ 0). Para una fila de vendedor da lo mismo que el presupuesto. El total de un nivel se calcula igual sobre el total, así que puede diferir un poco del tablero, que suma los promedios de cada vendedor, cuando algún vendedor no vendió un mes (decisión del usuario) |
| Promedio día | venta del mes ÷ días hábiles transcurridos (lunes a sábado sin festivos; el último día del mes cuenta; en un mes cerrado, todos los del mes). Es la regla de `pace.ts` de la UI |
| Cantidad | suma de unidades del mes |
| # referencias | referencias distintas con venta neta > 0 en la fila |
| # clientes | sucursales de cliente (`customer_key`) distintas con venta neta > 0 |
| # sucursales | igual que # clientes; se muestra cuando el nivel es el NIT |
| # proveedores | proveedores comerciales distintos con venta neta > 0 |

- Todas las medidas se calculan para el mes y, cuando aplica, para el año anterior (por ejemplo, #
  referencias AA).
- Los conteos cuentan solo combinaciones con venta neta positiva en el corte, como los clientes
  impactados del presupuesto.
- Atribución: en un mes abierto, todos los cortes usan la asignación de hoy; en un mes cerrado, la
  congelada.

### Tarjetas de avance

- Tres tarjetas, venta, margen y clientes impactados, con la misma identidad visual que el resumen de
  Presupuesto comercial: cifra real contra presupuesto y barra de avance.
- Suman el presupuesto de los vendedores que quedan en el filtro (todos los del alcance, un equipo, una
  regional o un vendedor). El margen se pondera como en el presupuesto.
- Solo los filtros de **vendedor, equipo y regional** cambian las tarjetas. Con otro filtro activo
  (proveedor, cliente, producto, etc.), las tarjetas siguen mostrando los vendedores filtrados y dicen
  que el presupuesto no se reparte por ese filtro.

### Consulta dinámica (API)

- **Clave nueva** `seguimiento-ventas` en el catálogo de módulos: áreas `bi` y `comercial`, solo
  lectura. Sigue la skill `modulo-con-permisos`. La lee todo miembro con rol de esas áreas sin
  concederla rol por rol (`member_read`, como Cambios de precio; decisión del usuario). Lo que ve
  cada uno lo limita su alcance de ventas.
- **Endpoint de consulta:** recibe el mes, los niveles (0 a 3 campos, sin repetir), los filtros
  (campo → lista de valores), el orden (una medida, ascendente o descendente) y la ruta del padre que
  se despliega (los valores de los niveles de arriba).
  - Devuelve las filas de **un nivel** con todas sus medidas, el total del nivel y si hay más filas.
  - Cada fila se despliega pidiendo el nivel siguiente con su ruta (carga perezosa), así nunca se
    arma el árbol completo.
  - Cada nivel trae hasta un tope de filas (por ejemplo 200) con «ver más».
- **Endpoint de opciones:** los valores de un campo, con buscador, dentro del alcance y del mes.
- **Endpoint de tarjetas:** el avance contra el presupuesto de los vendedores filtrados.
- **Alcance en el servidor:** se aplica antes de agrupar, en la consulta, las opciones y las tarjetas.
- **Meta de tiempo:** menos de 3 s por consulta con los 5 meses de cortes; nunca cerca de los 30 s del
  proxy.
- **Estado del mes:** abierto o cerrado y fecha de la última copia, como el tablero del presupuesto.

### Pantalla (UI)

- **Entrada y ruta:** entrada nueva junto a Presupuesto comercial, con la misma identidad visual (la
  de `budget-kpis.tsx` y `budget-table.tsx`). Ruta `/[area]/seguimiento-ventas` con
  `requireModule`.
- **Arriba:** selector de mes (los del presupuesto, con su estado) y las tres tarjetas.
- **Niveles:** hasta 3 selectores en orden. La vista arranca en **proveedor → grupo → producto** y
  hay un atajo para **cliente → sucursal → proveedor**.
- **Filtros:** cualquier campo, con varios valores, como chips.
- **Medidas:** se eligen columnas visibles; por defecto venta, venta AA, variación, margen, margen AA,
  promedio mes, promedio día y # referencias.
- **Tabla:** filas que se despliegan nivel por nivel, con orden por la columna.
- **URL:** el mes, los niveles, los filtros y el orden quedan en la URL, para compartir una vista.
- **Avisos:** un mes cerrado lo dice («Cerrado el … · congelado»); un mes abierto muestra la fecha de
  la última copia.
- **Pantallas pequeñas:** la tabla prioriza venta, variación y margen.

## Lo que decidió el usuario

- Módulo «Seguimiento de ventas», extensión de Presupuesto comercial, con su identidad visual.
- Por defecto, toda la venta del mes; cada usuario clasifica con filtros y niveles dinámicos.
- Hasta 3 niveles a elección, en cualquier orden.
- Campos de venta, cliente, vendedor, proveedor y producto de la lista de arriba, sin lista de precios
  ni bodega.
- Los cortes son los del presupuesto; al cerrar el presupuesto, el informe se cierra.
- Datos copiados a la plataforma por el job (enfoque 2); nada de cubo en memoria.
- Promedio mes: venta de los 3 meses ÷ meses con venta de la fila.
- C.O.: el de la bodega que despachó, si no tiene, el de la factura (como Ventas y márgenes).

## Llamadas del diseñador (corregibles)

- Promedio día con días hábiles JDH, igual que el ritmo del presupuesto.
- Margen sin recomponer.
- Tarjetas movidas solo por los filtros de vendedor, equipo y regional.
- Dimensiones con valores de hoy, incluso en un mes cerrado; solo la asignación de vendedor se
  congela.
- Atajo de vista inicial proveedor → grupo → producto.
- Clave de permiso propia `seguimiento-ventas`.
- Meses cerrados antes del módulo: los clientes del mes con el vendedor de la foto del presupuesto y
  las comparaciones con el de hoy, con aviso; desde ahora cerrar exige el detalle de los 5 meses.

## Lo que queda al constructor

- Nombres de tablas, índices (al menos `(period, customer_key)` y `(period, sku)`) y si conviene
  agregar previamente por `(period, customer_key, sku)` sin C.O. para las consultas que no usan C.O.
- La forma exacta del contrato del API y de la paginación por nivel.
- Cómo se resuelven los nombres de los proveedores comerciales y las etiquetas «(sin dato)».
- Si la carga inicial de la historia va en el job con un tope por corrida o en un comando aparte.
- Las pruebas que muestran que la venta de cada vendedor cuadra con el tablero del presupuesto.
