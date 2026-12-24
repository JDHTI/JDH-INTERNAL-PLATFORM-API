---
titulo: Cotizador
resumen: Qué referencias entran en una cotización, desde qué C.O. se costea, qué apoyos aplican, cómo se marca una línea bajo el mínimo, por qué estados pasa y quién ve cada cotización.
modulos: [cotizador]
orden: 45
---

El asesor arma la cotización de un cliente desde lo que le ha vendido, ajusta los precios y
descarga la oferta para el cliente. Si el cliente la acepta, la cotización puede pasar a BI para
actualizar o crear su lista de precios en SIESA.

Las cuentas de costo, margen objetivo, margen mínimo, precio mínimo y precio óptimo están en
[Costos y márgenes](costos-y-margenes.md). Cuánto aporta cada apoyo y cuál gana cuando hay
varios está en [Apoyos de proveedores](apoyos-proveedores.md). Aquí van las reglas propias del
Cotizador.

## Referencias del histórico de ventas {#cotizador-referencias-historico}

- **Qué hace:** arma la cotización con cada referencia que se le vendió al cliente en la ventana
  elegida (6 o 12 meses hacia atrás desde hoy). De cada referencia toma el último precio de venta.
- **Dónde aplica:** Cotizador › crear cotización y refrescar (columnas de último precio, fecha,
  documento y ventas en la ventana).
- **Cálculo:**
  ```formula
  precio de una venta = subtotal / cantidad   (neto de descuentos, antes de IVA, por unidad de inventario)
  último precio = de la última venta de cada C.O. que facturó, la de mayor precio
  ```
- **Excepciones:**
  - Solo cuentan ventas, no devoluciones, con cantidad y subtotal mayores que cero.
  - Dentro de un C.O., un empate de fecha va al documento de número mayor; entre C.O., un empate
    de precio va a la venta más reciente.
  - «Ventas en la ventana» cuenta todas las líneas vendidas de la referencia en el periodo.
  - Un vendedor o un coordinador solo ve las ventas de sus propias sucursales del cliente (ver
    [Cliente, sucursales y lista](cotizador.md#cotizador-cliente-y-sucursales)).
  - La cotización se puede crear vacía, sin el histórico: el asesor agrega las referencias y un
    refresco nunca trae el histórico.
  - Un cliente sin ventas en la ventana arranca vacío con el aviso «El cliente no tiene ventas en
    la ventana».
  - Máximo 3.000 referencias por cotización (configuración del servidor).
  - Los servicios (categoría SERVICIOS, como fletes) no entran aunque se hayan vendido en la
    ventana: solo se cotizan productos.
- **Ejemplo:** una caja de 45 unidades vendida a 149.551 da un último precio de 3.323,36 por
  unidad.
- **Desde:** Sin fecha registrada. La lectura solo de las sucursales propias rige desde el
  2026-12-04; los servicios quedan fuera desde el 2026-12-18.

## Empezar con uno o varios proveedores, o con una categoría {#cotizador-inicio-proveedor-categoria}

- **Qué hace:** al crear la cotización, el asesor puede elegir los proveedores comerciales que
  quiera, o una categoría, y la cotización arranca con todos sus productos activos que tienen
  existencia en las bodegas desde las que se costea el cliente.
- **Dónde aplica:** Cotizador › nueva cotización (selector de proveedores o categoría).
- **Excepciones:**
  - Proveedores o categoría, no los dos. Hasta 50 proveedores y una sola categoría.
  - Un proveedor sin productos con existencia no trae nada y no frena a los demás. Si ninguno de
    los elegidos tiene, la cotización no se crea y se avisa.
  - Se suma al histórico si la cotización lo trae; sin histórico, arranca solo con esos
    productos.
  - Si el cliente ya compró alguno de esos productos en la ventana de ventas, la línea trae su
    última venta (precio, fecha y documento), también cuando la cotización se crea sin histórico.
    El resto de lo que compró no entra. Aplica igual a las referencias que se agregan después.
  - Nunca entran servicios, productos inactivos ni productos sin existencia en esas bodegas.
  - No restringe: después se agregan o quitan referencias como en cualquier cotización.
  - Si los productos con existencia pasan de 3.000, o con el histórico pasan del máximo, no se
    crea y se avisa.
- **Desde:** 2026-12-18. Varios proveedores a la vez, desde el 2026-12-22.

## Unidad de empaque {#cotizador-unidad-empaque}

- **Qué hace:** cada línea muestra la unidad de empaque del producto (unidades por caja).
- **Dónde aplica:** Cotizador › líneas; maestro de productos.
- **Cálculo:**
  ```formula
  unidad de empaque = factor de empaque de SIESA; si viene vacío o en 0, 1 (se vende por unidad)
  ```
- **Excepciones:**
  - Un servicio no tiene unidad de empaque, y el maestro de productos no lista servicios.
- **Desde:** 2026-12-18.

## Referencias agregadas y quitadas {#cotizador-referencias-agregadas}

- **Qué hace:** el asesor suma referencias que el cliente no compró (pegando una lista o
  eligiéndolas en la búsqueda) y quita las que no van.
- **Dónde aplica:** Cotizador › agregar referencias y quitar selección.
- **Excepciones:**
  - Una referencia agregada se calcula igual que las del histórico, pero no tiene último precio,
    margen actual ni variación. Se conserva al refrescar.
  - Una referencia quitada de la selección no vuelve con un refresco; agregarla de nuevo la
    recupera.
  - Hasta 500 referencias por vez al agregar.
  - Antes de agregarlas, la ventana de agregar revisa su existencia en las bodegas desde las que
    se costea la cotización y aparta las que no tienen en «Productos sin existencia»: el asesor
    confirma si las agrega igual.
- **Desde:** Sin fecha registrada. Quitar cualquier referencia en bloque rige desde el
  2026-12-07; la revisión de existencia, desde el 2026-12-18.

## Referencias nuevas sin precio {#cotizador-referencias-sin-precio}

- **Qué hace:** una referencia agregada que el cliente nunca compró y a la que no se le puso
  precio nunca se pierde: sale en la oferta a su precio óptimo y, al pedir la lista, se guarda
  con ese precio. Antes de descargar el Excel o el PDF, la plataforma las lista: el asesor
  continúa (se les guarda el precio óptimo) o vuelve a corregirlas.
- **Dónde aplica:** Cotizador › descargar la oferta (Excel o PDF).
- **Cálculo:**
  ```formula
  precio que toma = precio óptimo; si no tiene, precio mínimo; redondeado hacia arriba al peso
  ```
- **Excepciones:**
  - Una referencia sin costo no tiene óptimo ni mínimo: no se le pone precio y el asesor debe
    ponérselo a mano.
  - «Continuar» es un cambio de precio como cualquier otro: la cotización vuelve a borrador (o
    sigue en corrección). Donde ya no se edita (enviada o aceptada), la oferta las trae igual al
    precio óptimo y la solicitud de lista lo guarda.
  - Las del histórico sin precio nuevo no entran: ya salen al último precio.
- **Desde:** 2026-12-18.

## Productos solo para cotización {#cotizador-productos-locales}

- **Qué hace:** permite cotizar un producto que no existe en SIESA, con descripción, proveedor
  opcional, precio antes de IVA e IVA de 19, 5 o 0 %. Recibe la referencia LOC-1, LOC-2… dentro
  de la cotización.
- **Dónde aplica:** Cotizador › crear producto; oferta al cliente (referencia «Por crear»).
- **Excepciones:**
  - No tiene costo, margen objetivo, apoyo ni unidad: la regla de margen no lo juzga y no cuenta
    en las líneas bajo el mínimo ni en las alertas.
  - Nunca sale en los archivos de SIESA, pero su precio sí basta para pedir la lista.
  - Un número LOC no se reutiliza aunque se quite el producto.
  - Si el producto se crea después en SIESA, se agrega como cualquier referencia y se quita el
    LOC.
- **Desde:** Sin fecha registrada.

## Referencias inactivas {#cotizador-referencias-inactivas}

- **Qué hace:** una referencia inactiva en SIESA se muestra marcada para reemplazarla.
- **Dónde aplica:** Cotizador › líneas de la cotización (aviso «Referencia inactiva en SIESA»).
- **Excepciones:**
  - No sale en los archivos de SIESA ni en la oferta, no cuenta en las líneas cambiadas y no
    tiene alerta bajo objetivo.
  - No impide pedir la lista y se puede quitar de la cotización.
- **Desde:** Sin fecha registrada.

## Cliente, sucursales y lista {#cotizador-cliente-y-sucursales}

- **Qué hace:** junta las sucursales del NIT para decidir el canal, la lista de precios, el
  margen, el C.O. que factura y el vendedor. Si son de canales distintos, manda el canal más alto:
  la cotización toma la lista, el margen y el vendedor de las sucursales de ese canal. Nunca
  bloquea la cotización; el vendedor valida los precios antes de enviarla.
- **Dónde aplica:** Cotizador › crear cotización, refrescar y asignar cliente a una cotización
  temporal (cabecera: canal, lista, C.O., vendedor y avisos).
- **Cálculo:**
  ```formula
  canal que manda = el primero que tenga alguna sucursal activa: Food Service, Market Apartadó, Masivo Food, Mayoristas
  lista = la de las sucursales de ese canal
  si tienen varias listas = la más alta, comparando los productos que comparten
  ```
- **Excepciones:**
  - El canal de cada sucursal es su [margen objetivo](costos-y-margenes.md#margen-objetivo-por-canal):
    Masivo Food depende del equipo del vendedor, y Salsamentarias cuenta como Mayoristas.
  - El orden de los canales es fijo: no se compara producto por producto.
  - La lista más alta es la que en promedio queda más cerca del mayor precio de cada producto
    compartido. Los precios marcador ($1 o menos) no cuentan. Si las listas no comparten
    productos, gana la que más se repite.
  - El C.O. que factura, y con él el costo, sale de todas las sucursales activas.
  - Por una sola sucursal (por ejemplo la mayorista), se usan su lista y su margen (ver
    [Cotización por sucursal](cotizador.md#cotizador-por-sucursal)).
  - Un empate va al primer valor encontrado, en el orden de las sucursales.
  - Las cuentas propias de la compañía (call center, cliente ocasional, servicios JDH y otras
    fijadas en la configuración del servidor) no votan mientras exista una sucursal comercial.
  - Un vendedor o un coordinador solo ve y cotiza sus propias sucursales del cliente. Un cliente
    sin ninguna sucursal suya está fuera de su cartera.
  - Sin lista en SIESA se usa la lista 1, con el aviso «El cliente no tiene lista de precios».
  - Avisos: sin canal, cliente sin sucursales activas, listas distintas, canales distintos, C.O.
    distintos, lista compartida con otros clientes, sin lista, sin ventas y lista 1.
  - Un refresco vuelve a leer las sucursales con la misma regla: un borrador anterior que se
    decidió por mayoría puede cambiar de lista y de margen.
- **Ejemplo:** un NIT con dos sucursales mayoristas en la lista 10U y una de Food Service en la
  001 se cotiza con la lista 001 y el margen Food Service.
- **Desde:** 2026-12-24. Entre el 2026-12-04 y esa fecha, con listas o canales distintos había que
  elegir una sucursal; antes decidía la mayoría. El empate al primero y las cuentas propias fuera
  de la decisión rigen desde el 2026-12-04.

## Cotización por sucursal {#cotizador-por-sucursal}

- **Qué hace:** un cliente con varias sucursales se cotiza completo o por una sola. Por sucursal,
  solo esa sucursal decide la lista, el canal, el C.O., el vendedor y la lista de margen, y las
  referencias salen de sus ventas.
- **Dónde aplica:** Cotizador › crear cotización › «Cotización por sucursal» (solo si el cliente
  tiene más de una sucursal activa); oferta (fila «Sucursal»).
- **Excepciones:**
  - Aplican los apoyos de esa sucursal (NIT-sucursal). En una cotización del NIT completo los
    apoyos de sucursal no aplican, salvo los de las propias sucursales de un vendedor o
    coordinador.
  - El refresco conserva la sucursal.
- **Desde:** 2026-11-24.

## Grupo empresarial {#cotizador-grupo-empresarial}

- **Qué hace:** cotiza un grupo empresarial completo como un solo cliente. Las sucursales de
  todos los NIT del grupo deciden por mayoría la lista, el canal y el C.O., y las referencias
  salen de las ventas de todo el grupo.
- **Dónde aplica:** Cotizador › crear cotización por grupo; oferta a nombre del grupo («Grupo
  empresarial» y cuántos NIT tiene, sin NIT).
- **Excepciones:**
  - Aquí sí decide la mayoría aunque las listas difieran, con el aviso «Las sucursales del
    cliente tienen listas de precios distintas».
  - El NIT de la cotización es el del cliente del grupo con más sucursales activas.
  - Aplican solo los apoyos generales y los del grupo. Un apoyo de un NIT del grupo no se
    extiende al grupo.
  - Un vendedor o un coordinador ve los grupos con al menos un cliente suyo, y solo cuentan sus
    sucursales.
  - El refresco vuelve a leer el grupo.
- **Desde:** 2026-11-19. Los apoyos de un NIT dejaron de cubrir al grupo el 2026-11-23.

## Cliente temporal {#cotizador-cliente-temporal}

- **Qué hace:** cotiza a un cliente que todavía no está en SIESA, con nombre y razón social
  (obligatorios), nombre comercial y NIT opcionales, y el C.O. desde donde se cotiza
  (obligatorio).
- **Dónde aplica:** Cotizador › crear cotización › cliente temporal.
- **Excepciones:**
  - Arranca vacía: sin ventas, sin lista, sin canal y sin vendedor. Las referencias se costean con
    las bodegas y la regional del C.O. elegido.
  - Lo crea cualquiera que cotice: la cartera de ventas no aplica.
  - Solo puede ir por creación de lista, nunca por actualización.
  - Mientras está en borrador o en corrección se le puede asignar su cliente de SIESA: toma la
    lista, el canal y el vendedor del cliente, conserva precios, cantidades, productos solo para
    cotización y C.O., y deja de ser temporal. Si las sucursales del cliente difieren, se elige
    la sucursal.
- **Desde:** Sin fecha registrada. Asignar el cliente de SIESA rige desde el 2026-12-10.

## C.O. que factura y C.O. del costo {#cotizador-co-del-costo}

- **Qué hace:** fija desde qué C.O. se costea la cotización. Arranca con el C.O. que factura al
  cliente, y el asesor puede cambiarlo por Nacional, por uno o por varios C.O., y dentro de cada
  C.O. marcar grupos de bodegas (principales, solicitudes puntuales, promocionales).
- **Dónde aplica:** Cotizador › C.O. del costo y comparación de C.O.
- **Excepciones:**
  - C.O. que factura: si alguna sucursal activa factura desde un C.O. de la Costa (004), gana el
    C.O. de la Costa más frecuente; si no, el más frecuente.
  - Un cliente que factura desde varios C.O. y cuya lista no tiene bodegas propias arranca en
    Nacional.
  - La elección del asesor se conserva al refrescar. Cambiarla recalcula costo, impuesto al
    licor, márgenes, existencias y cumplimiento de cada línea, conserva precios nuevos y
    cantidades, y devuelve la cotización a borrador.
  - Una lista con bodegas propias conserva sus bodegas aunque cambie el C.O., salvo que se
    marquen bodegas dentro del C.O.
  - Las existencias de cada línea son la suma de las bodegas vendibles de los C.O. elegidos (las
    17 principales en Nacional); nunca cuentan obsoletos, tránsito ni devoluciones.
  - Qué bodegas da cada C.O. y cómo gana el C.O. más costoso está en
    [Costos y márgenes](costos-y-margenes.md#costo-mas-alto-entre-co).
- **Desde:** Sin fecha registrada. Las existencias por C.O. rigen desde el 2026-11-19, las bodegas
  dentro de un C.O. desde el 2026-11-20 y la elección por grupos desde el 2026-11-25.

## Impuesto al licor de la línea {#cotizador-impuesto-licor}

- **Qué hace:** de los impuestos, la cotización solo lleva el impuesto al consumo de licores, por
  unidad. El IVA no se suma al precio de la línea.
- **Dónde aplica:** Cotizador › líneas (impuesto y precio con impuesto); oferta (columna Imp.
  consumo); archivos de SIESA.
- **Cálculo:**
  ```formula
  impuesto = el valor que SIESA tiene en la lista del cliente; si no lo tiene, el del maestro de márgenes según la regional
  regional = Costa si alguno de los C.O. del costo es el 004; en Nacional, la del C.O. que factura; si no, Nacional
  ```
- **Excepciones:** solo aplica a referencias con llave de impuesto al licor (0011 importados o
  0024 nacionales).
- **Desde:** Sin fecha registrada.

## Apoyos que entran en una cotización {#cotizador-apoyos-aplicables}

- **Qué hace:** a cada línea le busca los apoyos que cubren hoy al cliente y la referencia, y la
  precia con uno solo (el que trae más dinero; ver
  [Apoyos de proveedores](apoyos-proveedores.md#apoyo-prioridad)).
- **Dónde aplica:** Cotizador › apoyo aplicado y candidatos de cada línea.
- **Excepciones:**
  - Solo los activos de las clases Apoyo táctico, Actividad descuento temporal y Excepción margen
    JDH; no los anulados ni los desactivados.
  - Las condiciones especiales del libro de apoyos no se aplican.
  - Un apoyo en revisión o de una sola bodega se lista como candidato con el motivo y no se
    aplica.
  - Un apoyo con dinero que hoy no aporta nada (un $ Costo Apoyado por encima del costo) se lista
    como «Apoyo sin efecto», la línea avisa «Hay un apoyo que hoy no aporta dinero» y se precia
    como si no estuviera (desde el 2026-12-18).
  - Un rebate sobre ventas nunca se aplica: se liquida por periodo.
  - Por cliente aplica la jerarquía NIT-sucursal, NIT y grupo empresarial (ver
    [Apoyos de proveedores](apoyos-proveedores.md#apoyo-jerarquia-cliente)). En una cotización
    por grupo solo cuentan los apoyos generales y los del grupo.
  - Si el apoyo pide una cantidad mínima, se aplica igual y la línea avisa «El apoyo exige una
    cantidad mínima».
  - Si el apoyo trae su propio margen, ese es el margen objetivo de la línea.
  - Las excepciones JDH sin dinero (Margen mínimo autorizado y Precio mínimo autorizado) solo
    aplican si ningún apoyo con dinero cubre la línea. Un Precio mínimo autorizado deja como
    precio mínimo el precio autorizado y como óptimo el de lista (ver
    [Apoyos de proveedores](apoyos-proveedores.md#apoyo-precio-minimo-autorizado)).
  - La excepción de margen por categoría del cliente es siempre el margen mínimo de la línea,
    aunque haya otro apoyo; el óptimo queda el del apoyo o el de lista (ver
    [Apoyos de proveedores](apoyos-proveedores.md#apoyo-excepcion-margen-categoria)).
- **Desde:** 2026-11-17. Reglas de apoyos v2. La excepción por categoría y el Precio mínimo
  autorizado, desde el 2026-12-16.

## Cumplimiento de la línea {#cotizador-cumplimiento}

- **Qué hace:** a cada línea con precio nuevo le dice si cumple la regla de margen. Nunca bloquea:
  ni guardar precios ni pedir la lista.
- **Dónde aplica:** Cotizador › columna de cumplimiento y conteo de líneas bajo la regla; quien
  valida las ve contadas.
- **Cálculo:**
  ```formula
  cumple        si margen nuevo con apoyo ≥ margen mínimo
  bajo el mínimo si margen nuevo con apoyo < margen mínimo
  sin objetivo  si el producto no tiene margen para el cliente y ningún apoyo trae uno
  sin costo     si la referencia no tiene costo
  ```
- **Excepciones:**
  - El margen mínimo es el margen objetivo menos el umbral de negociación, o el del apoyo cuando
    trae margen mínimo autorizado JDH o margen garantizado (ver
    [Costos y márgenes](costos-y-margenes.md#margen-minimo)). Con un Precio mínimo autorizado es
    el margen de ese precio (1 − costo ÷ precio), y con una excepción por categoría, el de la
    categoría.
  - Los márgenes se comparan con seis decimales.
  - Cada cotización guarda el umbral con el que se armó y lo actualiza al refrescarse.
  - Un producto solo para cotización no se juzga.
- **Parámetro:** {{parametro:umbral_negociacion}} (Ajuste de criterios).
- **Ejemplo:** margen objetivo 20 % y umbral de 1 punto: un precio que deja 19 % con apoyo
  cumple; uno que deja 18,9 % queda bajo el mínimo y se puede enviar igual.
- **Desde:** Sin fecha registrada. El umbral se ajusta en Ajuste de criterios desde el
  2026-11-25.

## Alerta bajo objetivo {#cotizador-alerta-bajo-objetivo}

- **Qué hace:** resalta las líneas cuyo último precio, contando el apoyo, deja el margen por
  debajo del margen mínimo, para revisarlas y subirles el precio.
- **Dónde aplica:** Cotizador › líneas resaltadas y conteo de alertas en la cabecera.
- **Cálculo:**
  ```formula
  alerta si margen actual con apoyo < margen mínimo
  margen actual con apoyo = (último precio − (costo − apoyo)) / último precio
  ```
- **Excepciones:**
  - Si un apoyo cubre la línea y con él alcanza el mínimo, no se resalta.
  - No aplica a referencias inactivas ni a líneas sin último precio o sin costo.
- **Desde:** Sin fecha registrada.

## Estados con el cliente {#cotizador-estados-cliente}

- **Qué hace:** la cotización sigue al cliente. El asesor la descarga y la envía a mano; la
  plataforma solo registra lo que pasó.
- **Dónde aplica:** Cotizador › estado de la cotización y acciones Enviada, Respuesta del
  cliente, Corregir y Finalizar.
- **Cálculo:**
  ```formula
  borrador o en corrección → enviada al cliente      (el asesor la marca enviada)
  enviada, aceptada o rechazada → aceptada / rechazada (respuesta del cliente; se puede cambiar)
  rechazada → en corrección                           (se edita y se vuelve a enviar)
  enviada, aceptada o rechazada → finalizada
  aceptada → pendiente de validación                  (pedir la lista)
  ```
- **Excepciones:**
  - Solo se marca enviada si la oferta tiene al menos una referencia con precio. Cada envío
    suma al conteo de envíos y borra la respuesta anterior.
  - Enviada, aceptada o rechazada, la cotización queda congelada: no cambian precios, líneas,
    oferta ni C.O., y no se refresca.
  - Solo una rechazada se corrige; una enviada primero recibe la respuesta y una aceptada no se
    corrige. En corrección se edita como un borrador y sigue en corrección.
  - Finalizar desde enviada la cierra «Sin respuesta», con una nota opcional. Una finalizada se
    lee y se descarga, pero no cambia ni se borra.
  - Cualquier cambio de precios o líneas en un borrador lo deja en borrador.
- **Desde:** 2026-12-10. Antes la oferta no tenía seguimiento con el cliente.

## Validación de la lista de precios {#cotizador-validacion-lista}

- **Qué hace:** cuando el cliente acepta, el asesor pide actualizar o crear su lista en SIESA.
  BI valida, descarga los archivos y la marca cargada.
- **Dónde aplica:** Cotizador › «Continuar proceso»; Actualización de listas › panel de
  validación (también allí se validan las cotizaciones de cliente).
- **Cálculo:**
  ```formula
  aceptada → pendiente de validación → pendiente de carga → cargada
  pendiente de validación → aceptada   (BI la devuelve con un motivo, o el asesor la retira)
  ```
- **Excepciones:**
  - Pedir la lista exige al menos una referencia activa con precio nuevo, con unidad y en pesos
    enteros. Las líneas bajo el mínimo, sin objetivo o sin costo pasan marcadas.
  - Pendiente de validación, la cotización no se edita: el cliente la aceptó así.
  - Devuelta por BI vuelve a aceptada, no a borrador. Quien valida debe escribir el motivo (salvo
    en sus propias cotizaciones).
  - Pendiente de carga, cargada o finalizada ya no cambia, ni para BI: para volver a cotizar se
    crea otra.
  - La fecha de activación es mañana si no se da, y nunca anterior a hoy. Si pasa mientras espera
    la validación, al validar queda la fecha del día; si pasa mientras espera la carga, los
    archivos salen con la fecha de hoy.
  - Al validar, quien valida puede cambiar la fecha de activación por hoy o un día posterior; si
    no la cambia, queda la que pidió el asesor.
  - Validan los miembros de BI con el cotizador, quienes validan Actualización de listas y los
    administradores.
  - Al pedir la lista, BI recibe una notificación en la campana de la plataforma («Cotización por
    validar») que abre la cotización en Actualización de listas › Cotizaciones. Si la
    notificación falla, la solicitud queda igual.
- **Desde:** 2026-11-19 (BI valida solo la lista; la oferta no pasa por validación). Desde el
  2026-12-10 solo una cotización aceptada pide la lista. La fecha de activación vencida se
  corrige desde el 2026-11-20, y quien valida la escoge desde el 2026-12-16. La notificación a
  BI rige desde el 2026-12-18.

## Actualización o creación de la lista {#cotizador-actualizacion-o-creacion}

- **Qué hace:** decide si los archivos de SIESA escriben en la lista que el cliente tiene
  asignada (actualización) o crean una lista nueva (creación).
- **Dónde aplica:** Cotizador › pedir la lista; validación de BI.
- **Excepciones:**
  - Actualización escribe siempre en una lista asignada al cliente; no se puede elegir una ajena.
    Si la lista es compartida, el cambio llega a todos sus clientes.
  - Un cliente en la lista 1 y un cliente temporal siempre van por creación.
  - En una creación el código lo da quien valida: de 1 a 3 letras o números, distinto de la
    lista 1 y de la del cliente, que no exista en SIESA ni lo haya tomado otra creación ya
    validada. La plataforma ofrece los códigos de 3 caracteres libres.
  - La descripción de la lista nueva la propone el asesor y la puede cambiar quien valida; por
    defecto es el nombre del cliente, en mayúsculas y sin tildes, hasta 40 caracteres. Nunca
    empieza por «COTIZADOR»: si la trae (el valor por defecto anterior), se quita, también en las
    ya validadas que esperan la carga.
  - Asignar la lista nueva al cliente se hace a mano en SIESA.
  - Si las sucursales del NIT tienen varias listas, al pedir la actualización se elige cuál se
    actualiza (nunca la lista 1), o se crea una nueva. Si BI devuelve la cotización, se vuelve a
    elegir. No aplica a las cotizaciones por sucursal ni por grupo empresarial. Rige desde el
    2026-12-24.
- **Desde:** Sin fecha registrada. Los códigos libres se ofrecen desde el 2026-11-19. La
  descripción sin «COTIZADOR» rige desde el 2026-12-18 (dañaba la carga del plano en SIESA).

## Borradores sin enviar {#cotizador-borradores-vencidos}

- **Qué hace:** una cotización de cliente que sigue en borrador, nunca se marcó enviada al
  cliente y no está pedida a validación se borra por completo a los 30 días de creada. La
  cotización muestra el día en que se borrará.
- **Dónde aplica:** Cotizador › lista de cotizaciones (aviso de borrado).
- **Excepciones:**
  - No se borran las que se enviaron al cliente, las que están en corrección ni las
    actualizaciones de lista.
  - Corre en una tarea diaria a las 00:15.
- **Desde:** 2026-11-23.

## Quién cotiza y quién ve cada cotización {#cotizador-quien-ve}

- **Qué hace:** cada persona ve las cotizaciones que creó; algunas personas ven más.
- **Dónde aplica:** Cotizador › lista de cotizaciones («Todas» o «Mi equipo») y detalle.
- **Excepciones:**
  - **Asesor:** cotiza los clientes de su cartera y ve y edita solo lo que creó.
  - **Coordinador** del maestro comercial: ve sus cotizaciones y las de los clientes de los
    vendedores de su equipo. Edita con permiso completo las que creó uno de sus vendedores (también
    las de clientes temporales o vacías); las de clientes de su equipo que creó otra persona solo
    las ve.
  - **Director** de Comercial (permiso Director comercial dado por nombre, o el líder del área):
    ve todas las cotizaciones de cliente y todos los clientes, y edita solo las que creó.
  - **Call center:** cotiza a cualquier cliente; cada operador ve solo lo que creó y el líder del
    área ve las de todos sus miembros. El call center no valida.
  - **BI y administradores:** ven, editan y borran cualquier cotización, y validan.
  - **Reemplazos y supernumerarios:** cotizan también los clientes de los vendedores que se les
    asignen, mientras dure la delegación (ver [Delegación de clientes](delegacion-clientes.md)).
  - Ver la cotización no da permiso de editarla.
- **Desde:** 2026-11-23. Los coordinadores editan lo que crea su equipo desde el 2026-12-10.

## Oferta al cliente {#cotizador-oferta}

- **Qué hace:** arma la oferta que se descarga para el cliente. Nunca lleva costo, márgenes,
  apoyos ni datos de la regla.
- **Dónde aplica:** Cotizador › oferta (Excel o PDF) y ajustes de la oferta.
- **Cálculo:**
  ```formula
  precio de oferta = precio nuevo; si no hay, el último precio; si tampoco, el óptimo (o el mínimo)
  precio con IVA = redondeo(precio × (1 + IVA) + impuesto al licor por unidad)
  variación = precio nuevo / último precio − 1
  válida hasta = día en que se fijó la vigencia + días de vigencia
  ```
- **Excepciones:**
  - Líneas: por defecto, las activas con precio nuevo (también los productos solo para
    cotización) y las agregadas sin precio, a su precio óptimo; con «todas», cada línea activa
    con precio de oferta. Una inactiva nunca va. Con
    cantidades, una línea con cantidad va aunque no tenga precio nuevo, al último precio.
  - Vigencia de 1 a 365 días, 15 por defecto. Cambiarla la hace empezar hoy.
  - Condiciones: primero «Precios válidos hasta el …» y luego las del asesor, hasta 20 de hasta
    300 caracteres.
  - La columna de variación solo sale si el asesor la activa; queda vacía en una línea sin precio
    nuevo o sin último precio.
  - El asesor (nombre, correo y celular del vendedor del cliente) sale por defecto; se puede
    quitar.
  - Con cantidades (en unidades de inventario, hasta dos decimales): base = cantidad × precio, IVA
    sobre la base, impuesto al licor = cantidad × impuesto por unidad; todo redondeado al peso. Un
    IVA desconocido cuenta como 0 %.
  - Los ajustes de la oferta solo se cambian en borrador o en corrección.
  - El Excel siempre lleva la columna «Cantidad»: con cantidades, la cotizada; sin ellas, vacía,
    para que el cliente la llene y la devuelva como pedido.
  - Las referencias nuevas sin precio se revisan antes de descargar (ver
    [Referencias nuevas sin precio](cotizador.md#cotizador-referencias-sin-precio)).
- **Desde:** Sin fecha registrada. La vigencia de 15 días rige desde el 2026-11-20 (antes 30; las
  ya guardadas conservan la suya). La columna «Cantidad» sin cantidades, desde el 2026-12-18.
