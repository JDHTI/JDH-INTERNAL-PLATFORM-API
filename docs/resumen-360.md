# Resumen 360

Una sola página con el inventario, los días, el capital, las cuentas por pagar a proveedores, las ventas, las ODC pendientes y las compras de un período (2026-12-24, fase 1). En el menú va justo debajo de «Resumen del área».

- La API está en `app/modules/summary360`, bajo `/api/v1/summary360`.
- Es de solo lectura: quien lee el módulo lo ve completo.
- La maqueta salió de la App de Negociaciones. Esta fase construye lo que el DWH reproduce; lo demás queda en [«Por definir»](#por-definir).

## Permisos

| Clave | Áreas por defecto | `read` | `manage` |
| --- | --- | --- | --- |
| `resumen-360` | BI y Abastecimiento | `GET /summary360`, las opciones de filtros (`/inventory/options`) y el buscador de proveedores (`/commercial/suppliers`) | — |

## Filtros

| Filtro | Qué es | A qué aplica |
| --- | --- | --- |
| `year`, `month` | un año completo (por defecto el actual, hasta hoy) o un mes de ese año | a todo, salvo las ODC pendientes, que son la foto de hoy |
| `co` | C.O.; sin él, nacional | inventario, ventas, ODC y compras |
| `category`, `subcategory`, `line`, `manufacturer`, `supplier` | valores del producto; el proveedor es el comercial | inventario, ventas, ODC y compras |
| `channel` | canal del cliente | solo ventas y márgenes |

Las cuentas por pagar no se filtran: siempre son nacionales. El capital neto solo sale sin filtros de C.O., producto ni canal.

## Reglas (decididas con el usuario el 2026-12-24)

**Inventario a costo.** Viene de `consumo.inventario_corte` (`costo_prom_total`):
- Se toma el último corte del último mes del período. El mes en curso tiene el corte de hoy (`as_of = hoy`); un mes cerrado, su cierre (`as_of = cierre`).
- Los cierres quedaron corregidos en el DWH el 2026-12-24 (dwh-agent, PR #187).

**Inventario vendible.** Es todo menos:
- las bodegas promocionales (`bodegas.promocional = 'Si'`);
- las bodegas de averías y similares, por su descripción: averías, devoluciones a proveedor, obsoletos y corta fecha, diferencias de inventario, no conformes y vencidos.

  En diciembre de 2026 son, entre otras, BTA2, BAQ3, OCC2, MDE12 y CTG2 (averías); BTA7, MDE18, BAQ5, OCC6, BGA6 y CTG7 (devoluciones a proveedor); MDE23 (obsoletos y corta fecha); MDE21, BTA12 y BAQ4 (diferencias de inventario).

**Días de inventario** = inventario vendible ÷ (venta a costo del período ÷ días calendario del período).

**Capital comprometido** = inventario a costo + ODC pendientes antes de IVA. Las ODC son la foto de hoy, como en ODC pendientes.

**Cuentas por pagar a proveedores.** Vienen de `consumo.cuentas_por_pagar`:
- Son el saldo de las cuentas 2205 (proveedores nacionales) y 2210 (proveedores del exterior) al último día del período, o a hoy si el período está abierto.
- Van con IVA, como en contabilidad. El saldo es −Σ `neto` con `fecha_movimiento` ≤ corte. Al 30 nov 2026 eran $53.971 M.
- No incluyen el leasing con bancos (2120, $1.603 M al 30 nov), que la maqueta sí sumaba. Tampoco restan los anticipos (133005).
- **Días de pago** = por pagar ÷ (compras con IVA del período ÷ días). Las compras con IVA son `valor_neto_local` de EA, DE y la mercancía importada.

**Capital neto en inventario** = inventario vendible − cuentas por pagar. Mezcla inventario sin IVA con deuda con IVA, y la respuesta lo advierte. Solo sale nacional.

**Ventas, venta a costo y margen bruto.** Vienen de la copia de [Ventas y márgenes](ventas-margenes.md): venta neta sin descuentos comerciales, C.O. de la bodega y canal actual del cliente.
- El margen bruto 2026 da 17,3 % y no el 16,7 % de la maqueta. El costo de la maqueta no se pudo reproducir (dwh-agent).

**Compras ingresadas.** Es la regla de [Compras ingresadas](compras.md): nacional + mercancía importada, neto de devoluciones, antes de IVA.

**Tabla de márgenes.** Tiene dos columnas: el último mes del período (el mes en curso si está abierto) y el período completo.
- Por ahora trae venta, venta a costo, margen bruto y su %.
- Las filas de apoyos tácticos, notas de proveedor, margen recompuesto, gasto logístico y margen después de logística van en `null` hasta que se definan.

**Gráfica.** Muestra, por cada mes del año elegido, el inventario al último corte del mes y la venta a costo del mes.

## Por definir

La respuesta los trae en `to_define`, para que la pantalla los muestre.

1. **Margen recompuesto** (apoyos tácticos + notas de proveedor):
   - Las notas están juntas en `consumo.movimientos_auxiliares`, cuentas 613597, 613598 y 613599, con signo negativo, por tercero y mes de contabilización: $17.022 M en 2026.
   - La maqueta las separa en tácticos ($10.744 M) y notas ($2.526 M).
   - Falta la regla para clasificarlas y para llevarlas al mes de la venta y no al de la nota.
2. **Gasto logístico y margen después de logística.** Está en `movimientos_auxiliares`: `id_mayor_n2 = '52'`, centros de costo 31 (distribución), 32 (bajo techo) y 35 (abastecimiento), por `id_co`, sin períodos 13. Falta decidir:
   - Si va con o sin OPL. Ene–nov 2026: $29.772 M sin OPL y $32.345 M con OPL. La maqueta dice «sin OPL», pero su valor se parece al de con OPL.
   - La base del reparto. Por C.O. es almacenamiento según inventario y lo demás según venta a costo; el documento de la App de Negociaciones usa volumen (m³).
   - El reparto de la nómina (5205), que viene agregada.
3. **GMROI** (margen recompuesto anualizado ÷ inventario promedio) y **GMROI de la compañía** (margen de contribución ÷ inventario de cierre):
   - Dependen de 1 y 2 y de las mermas.
   - Las mermas no están en `consumo`. Los candidatos son los movimientos de inventario 602, 603 y 611.
   - El inventario promedio ya se puede calcular: los 12 cierres 202512–202611 están completos, con un promedio de $28.091 M.
4. **Inventario vendible de la maqueta.** La maqueta da $31.950 M. Su base no coincide con el DWH (31.060 vendible al 30 nov supera el total de 30.981). Si el área quiere otra lista de bodegas, se ajusta el patrón `UNSELLABLE_PATTERN`.

## Lectura

- Las cifras de las otras vistas salen de sus servicios: la copia de Ventas y márgenes, ODC pendientes y Compras ingresadas, con sus cachés. Así la página y esas vistas siempre coinciden.
- Las lecturas propias van marcadas `/* plataforma:resumen-360 */`:
  - **Cortes de inventario:** un año en 0,4 s.
  - **Cuentas por pagar:** el saldo recorre todos los movimientos hasta el corte (11 M de filas, unos 13 s). Se guarda 6 horas. Agrupar por cuenta hace que el DWH use hash join; filtrar por cuenta sola cae en un nested loop que no termina.
  - **Compras con IVA:** unos 3 s.
- Todo se lee a la vez con un tope de `INVENTORY_DWH_TIMEOUT_SECONDS` (25 s); si se pasa, la API responde 503 «intenta de nuevo».
- Las cuentas por pagar pueden usar lo que queda del tope. Si no alcanzan, la página sale sin ellas y con un aviso en `warnings`; la lectura sigue y el siguiente intento las trae de la caché.
- **Pendiente con el DWH:** una vista o tabla de saldos de proveedores por día o por mes, para que las cuentas por pagar no recorran 11 M de filas.
