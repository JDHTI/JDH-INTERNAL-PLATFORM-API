"""Whether a retained order line meets a supplier support.

The file gives the price and the order margin of each line, not its cost. With the
workbook formulas (``margin = 1 - cost / price``) the cost is ``price x (1 - margin)``,
and the margin a support brings back is

    effective margin = 1 - (cost - supplier amount) / price = margin + supplier amount / price

Every per-unit method is reduced to the supplier amount as a share of the cost (``share``).
Then ``amount / price = share x (1 - margin)``. A percentage support uses ratios taken inside
the support itself; one written in pesos uses the order's own cost when it is in the same unit
(:func:`comparable_cost`), so its pesos count whole, and else the support's ratio too.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.commercial_masters.domain.margins import (
    channel_field,
    is_wholesale_channel,
    margin_for,
)
from app.modules.order_validation.domain import vocabulary
from app.modules.order_validation.domain.entities import (
    Agreement,
    AgreementCheck,
    CustomerScope,
    InventoryInfo,
    LineResult,
    OrderAlert,
    OrderLine,
    OrderPolicy,
    ProductInfo,
)
from app.modules.supplier_supports.domain import pricing
from app.modules.supplier_supports.domain.pricing import (
    GUARANTEED_METHOD,
    guaranteed_share,
    per_unit,
    unit_amount,
)
from app.modules.supplier_supports.domain.validity import validity_on
from app.modules.supplier_supports.domain.vocabulary import (
    CATEGORY_METHOD,
    PRICE_FLOOR_METHOD,
    PROMO_WAREHOUSES,
)

ONE = Decimal(1)
ZERO = Decimal(0)
# Margins are compared at six decimals (the precision of the support columns), so a
# margin equal to the target on paper is not rejected by a rounding remainder.
QUANTUM = Decimal("0.000001")

APPLIES = "aplica"
OUT_OF_DATE = "fuera_de_vigencia"
OUT_OF_SCOPE = "fuera_de_alcance"
FULL_MARGIN = "margen_100"
# 2026-11-27: a 100 % margin line whose warehouse has stock is releasable, and a line whose
# warehouse average cost is 0 or 1 has a free price.
STOCKED_FULL_MARGIN = "margen_100_con_existencias"
FREE_PRICE = "precio_libre"
COST_MISMATCH = "costo_distinto"
# The cost the file implies and the warehouse's average cost differ when more than 1 % apart.
COST_TOLERANCE = Decimal("0.01")
# Two costs further apart than this are in different units: a box holds at least two units.
UNIT_RATIO = Decimal("1.4")
DEFAULT_POLICY = OrderPolicy()

BASIS = {
    "margin_list": "lista",
    "margin_wholesale": "mayoristas",
    "margin_mass_food": "masivo_food",
    "margin_market": "market",
}
_BASIS_LABEL = {
    "lista": "margen Food Service",
    "mayoristas": "margen mayoristas",
    "masivo_food": "margen Masivo Food",
    "market": "margen Market Apartadó",
}
AMOUNT_METHODS = pricing.AMOUNT_METHODS
# Supports SIESA carries as a discount at the foot of the invoice (BI, 2026-12-14): they count
# only for the discount the order line carries, whatever the supplier.
TEMPORARY_ACTIVITY = "actividad_temporal"
# A line with a discount whose reference has temporary activities, none in force on the day of
# the validation (BI, 2026-12-15).
BADLY_SET_DISCOUNT = "descuento_mal_montado"
# Where a line's discount comes from, for the screens.
DISCOUNT_ACTIVITY = "actividad_temporal"
DISCOUNT_CUSTOMER = "cliente"
DISCOUNT_BADLY_SET = "mal_montado"
# A discount on a reference whose temporary activity ended before the validation (2026-12-21).
DISCOUNT_EXPIRED_ACTIVITY = "actividad_vencida"


def _temporary(agreement: Agreement) -> bool:
    return agreement.kind == TEMPORARY_ACTIVITY


def expired_activity(
    agreement: Agreement, line: OrderLine, customer: CustomerScope | None, today: date
) -> bool:
    """A temporary activity that would cover the line but ended before ``today``, the day of
    the validation (BI, 2026-12-21). Once it ended the reference is a normal product: the
    activity is neither a support out of date nor a reason to hold a discount."""

    return (
        _temporary(agreement)
        and agreement.valid_to is not None
        and agreement.valid_to < today
        and scope_of(agreement, line, customer, today) == OUT_OF_DATE
    )


def _day(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value else "sin fecha"


def badly_set_discount(
    line: OrderLine, scopes: Sequence[tuple[Agreement, str]], today: date
) -> str | None:
    """Why a line's discount is badly set, or ``None`` when it is not.

    SIESA carries a temporary activity as a discount at the foot of the invoice. When the line
    carries a discount and its reference has temporary activities for it (``scopes``: each
    support with :func:`scope_of` on ``today``, the day of the validation), one must be in
    force. If none is, the latest one tells why: it has not started. An activity that ended
    never reaches here (:func:`expired_activity`, 2026-12-21): the line is a normal product.
    """

    if not line.discount_pct or line.discount_pct <= ZERO:
        return None
    activities = [item for item, scope in scopes if _temporary(item) and scope != OUT_OF_SCOPE]
    if not activities or any(_temporary(item) and scope == APPLIES for item, scope in scopes):
        return None
    latest = max(
        activities,
        key=lambda item: (item.valid_to or date.max, item.valid_from or date.min),
    )
    verb = "rige" if latest.valid_from is not None and latest.valid_from > today else "rigió"
    return (
        f"Descuento mal montado: la línea trae {pct(line.discount_pct)} de descuento y la "
        f"actividad temporal de la referencia {verb} del {_day(latest.valid_from)} al "
        f"{_day(latest.valid_to)}, no en el día de la validación"
    )


def discount_source(line: OrderLine, result: LineResult) -> str | None:
    """Where a line's discount comes from: a temporary activity in force, badly set (an
    activity that has not started), after an activity that ended (the line is a normal
    product, the discount is only marked) or the customer (no activity in the master).
    ``None`` without one."""

    if not line.discount_pct or line.discount_pct <= ZERO:
        return None
    if result.reason == BADLY_SET_DISCOUNT:
        return DISCOUNT_BADLY_SET
    if any(item.kind == TEMPORARY_ACTIVITY for item in result.checks):
        return DISCOUNT_ACTIVITY
    if result.expired_activity:
        return DISCOUNT_EXPIRED_ACTIVITY
    return DISCOUNT_CUSTOMER


def pct(value: Decimal | None) -> str:
    """A fraction as a Spanish percentage (0.1825 -> ``18,25 %``)."""

    if value is None:
        return "—"
    return f"{value * 100:.2f} %".replace(".", ",")


def _round(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(QUANTUM)


_NO_ID = UUID(int=0)


def whole_groups(
    items: Iterable[tuple[Agreement, bool]], own: Collection[str] = ()
) -> list[Agreement]:
    """A business group's support covers every customer of its group (2026-11-20), also
    one that joined after it was loaded.

    ``items`` pairs each support with its ``group_wide`` flag. A group's copies (one per
    customer) become one support with no NIT and no branch, which :func:`scope_of` matches
    by the customer's group, and collapse into one: the copy of a customer in ``own`` when
    there is one (its id and DWH cost), else the first.
    """

    kept: dict[Agreement, Agreement] = {}
    for item, group_wide in items:
        if not group_wide or not item.customer_group:
            kept[item] = item
            continue
        whole = replace(item, customer_nit=None, customer_branch_id=None)
        key = replace(whole, id=_NO_ID, dwh_unit_cost=None)
        if key not in kept or item.customer_nit in own:
            kept[key] = whole
    return list(kept.values())


# How specific a support is about the customer (2026-11-24): NIT-sucursal > NIT > business
# group. A support for no customer (by channel, regional, ...) is not in the hierarchy.
GENERAL_LEVEL = 0
GROUP_LEVEL = 1
NIT_LEVEL = 2
BRANCH_LEVEL = 3
LEVEL_LABELS = {BRANCH_LEVEL: "NIT-sucursal", NIT_LEVEL: "NIT", GROUP_LEVEL: "grupo empresarial"}


def customer_level(
    nit: str | None, branch_id: str | None, group: str | None, group_wide: bool = False
) -> int:
    """The level of a support in the customer hierarchy.

    A NIT support also carries its customer's group (the master fills it); only a group's
    support (``group_wide``, or a group with no NIT) is at the group level.
    """

    if nit and branch_id and not group_wide:
        return BRANCH_LEVEL
    if nit and not group_wide:
        return NIT_LEVEL
    if group:
        return GROUP_LEVEL
    return GENERAL_LEVEL


def agreement_level(agreement: Agreement) -> int:
    """:func:`customer_level` of an agreement (a group's copies have no NIT here)."""

    return customer_level(
        agreement.customer_nit, agreement.customer_branch_id, agreement.customer_group
    )


def most_specific[T](items: Iterable[T], level: Callable[[T], int]) -> list[T]:
    """The hierarchy of supports for one line (2026-11-24): the most specific customer level
    among the supports that apply replaces the others. A NIT-sucursal support leaves out the
    NIT's and the group's; without one, a NIT support leaves out the group's. Supports for no
    customer are kept.
    """

    found = list(items)
    top = max((level(item) for item in found), default=GENERAL_LEVEL)
    return [item for item in found if level(item) in (GENERAL_LEVEL, top)]


def _label(value: str) -> str:
    return " ".join(value.upper().split())


def _same_label(left: str, right: str) -> bool:
    """Scope labels match when equal or when one is the plural/longer form of the other.

    Supports say ``RESTAURANTE`` where the client master says ``RESTAURANTES``.
    """

    first, second = _label(left), _label(right)
    return first == second or first.startswith(second) or second.startswith(first)


def _covers(allowed: Sequence[str], values: Iterable[str]) -> bool:
    return any(_same_label(item, value) for item in allowed for value in values if value)


def scope_of(
    agreement: Agreement, line: OrderLine, customer: CustomerScope | None, day: date
) -> str:
    """Whether an agreement covers a line on the order day.

    An empty scope field means "all", as in the supports master. Regional and business
    unit come from the client master (the file does not carry them); when the client is
    unknown, an agreement restricted to them does not apply.

    Returns:
        str: :data:`APPLIES`, :data:`OUT_OF_DATE` (it would cover the line on another
        day) or :data:`OUT_OF_SCOPE`.
    """

    if agreement.supplier_code and agreement.supplier_code != line.supplier_code:
        return OUT_OF_SCOPE
    if agreement.customer_nit and agreement.customer_nit != line.customer_nit:
        return OUT_OF_SCOPE
    if agreement.customer_group and not agreement.customer_nit:
        # A business group's support without a NIT covers every customer of the group.
        group = customer.business_group if customer else None
        if not group or _label(group) != _label(agreement.customer_group):
            return OUT_OF_SCOPE
    if agreement.customer_branch_id and not (
        customer and agreement.customer_branch_id in customer.branches
    ):
        # A NIT-sucursal support covers that branch only (2026-11-24): ``branches`` is the
        # branch quoted or sold to, empty for the NIT as a whole (the order file has none).
        return OUT_OF_SCOPE
    if agreement.product_sku and agreement.product_sku != line.sku:
        return OUT_OF_SCOPE
    if agreement.product_category and _label(agreement.product_category) != _label(
        line.category or ""
    ):
        # A margin exception by category covers only the products of its category.
        return OUT_OF_SCOPE
    if agreement.warehouse and _label(agreement.warehouse) != _label(line.warehouse or ""):
        return OUT_OF_SCOPE
    if (
        not agreement.promo_warehouses
        and line.warehouse
        and _label(line.warehouse) in PROMO_WAREHOUSES
    ):
        # A promotional warehouse (group 23) goes at its own cost unless the support says so.
        return OUT_OF_SCOPE
    if agreement.channels:
        channels = {line.channel or "", *(customer.channels if customer else ())}
        if not _covers(agreement.channels, channels):
            return OUT_OF_SCOPE
    if agreement.regionals and not (customer and _covers(agreement.regionals, customer.regionals)):
        return OUT_OF_SCOPE
    if agreement.business_units and not (
        customer and _covers(agreement.business_units, customer.business_units)
    ):
        return OUT_OF_SCOPE
    if validity_on(agreement.valid_from, agreement.valid_to, day) != "vigente":
        return OUT_OF_DATE
    return APPLIES


_HOW = {
    "pct_costo": "{value} sobre el costo",
    "pct_precio_lista": "{value} sobre el precio lista",
    "valor_unidad": "{money} en costo por unidad",
    "valor_precio_lista": "{money} sobre el precio lista por unidad",
    "costo_neto": "costo apoyado {money} por unidad",
}


def share_of_cost(
    agreement: Agreement,
    cost: Decimal | None = None,
    target: Decimal | None = None,
    margin: Decimal | None = None,
) -> tuple[Decimal | None, str]:
    """Supplier amount ($ Apoyo) as a share of the cost, and how it was obtained.

    Rules v2: the amount is :func:`unit_amount` per inventory unit, with the list price at
    the customer's optimal margin (``target``: list price = cost / (1 − target)). The cost is
    the line's when it is known (the quoter, and the validator for a support in pesos:
    :func:`comparable_cost`), else the support's DWH cost. Without either, the references stored
    with the support decide, as before.

    A % Margen Garantizado pays what is missing to reach its margin at the price sold: from
    the line's ``margin`` without the support it is ``max(0, (g − m) / (1 − m))`` of the cost
    (the margin with it is ``max(m, g)``); without a sale margin, at the list price
    (``target``). With the supplier's minimum margin ``s`` set (2026-11-23) the share is fixed,
    ``(g − s) / (1 − s)``: what it pays at its supported price ``cost / (1 − s)``, whatever
    the price sold at.

    Returns:
        tuple[Decimal | None, str]: The share, or ``None`` with the reason it is unknown.
    """

    if agreement.calc_method == GUARANTEED_METHOD:
        guaranteed = agreement.target_margin_pct
        if guaranteed is None:
            return None, "el margen garantizado no tiene margen"
        supplier_min = agreement.supplier_min_margin_pct
        if supplier_min is not None:
            share = guaranteed_share(supplier_min, guaranteed)
            if share is None:
                return None, "el margen mínimo del proveedor no es válido"
            return share, (
                f"margen garantizado {pct(guaranteed)} desde el mínimo del proveedor "
                f"{pct(supplier_min)}"
            )
        share = guaranteed_share(margin if margin is not None else target, guaranteed)
        if share is None:
            return None, "sin margen de venta ni margen objetivo para el margen garantizado"
        return share, f"margen garantizado {pct(guaranteed)}"
    value = agreement.supplier_value
    if value is None:
        return None, "el apoyo no tiene valor"
    method = agreement.calc_method
    base = cost if cost is not None and cost > 0 else agreement.dwh_unit_cost
    if base is not None and base > 0:
        listed = price_at(base, target)
        if listed is None and agreement.reference_cost and agreement.reference_list_price:
            listed = base * agreement.reference_list_price / agreement.reference_cost
        amount = unit_amount(
            method,
            value,
            cost=base,
            list_price=listed,
            value_unit=agreement.value_unit,
            pack_factor=agreement.pack_factor,
            guaranteed_margin=agreement.target_margin_pct,
        )
        if amount is not None:
            shown = per_unit(value, agreement.value_unit, agreement.pack_factor)
            how = _HOW[method].format(value=pct(value), money=f"{shown:,.2f}")
            return max(ZERO, amount / base), how
    return _share_from_references(agreement)


def comparable_cost(agreement: Agreement, line: OrderLine) -> Decimal | None:
    """The order line's own cost per unit, for a support written in pesos (BI, 2026-12-22).

    The supplier's pesos are fixed: a supported cost of $39.569,67 is that, whatever cost the
    order carries. The support's DWH cost has the family's cost increase and the order's does
    not, so the DWH proportion applied to the order's cost moved the margin (1419, Familia,
    PV-00004043: 17,33 % instead of 17,00 %). Taken over the line's cost the pesos stay whole.

    ``None`` keeps the proportion of the DWH cost: a percentage support (the same proportion on
    any cost), no cost to compare with, or an order in another unit (box against unit), told by
    a cost more than :data:`UNIT_RATIO` times the other.
    """

    dwh = agreement.dwh_unit_cost
    if agreement.calc_method not in pricing.MONEY_METHODS or dwh is None or dwh <= ZERO:
        return None
    if line.unit_price is None or line.margin_pct is None:
        return None
    cost = line.unit_price * (ONE - (line.discount_pct or ZERO)) * (ONE - line.margin_pct)
    if cost <= ZERO or max(cost / dwh, dwh / cost) > UNIT_RATIO:
        return None
    return cost


def floor_price(agreement: Agreement) -> Decimal | None:
    """The price a «Precio mínimo autorizado» allows, per inventory unit (a box price ÷ the
    pack factor); ``None`` for any other type or without a positive price."""

    if agreement.calc_method != PRICE_FLOOR_METHOD:
        return None
    price = per_unit(agreement.supplier_value, agreement.value_unit, agreement.pack_factor)
    return price if price is not None and price > ZERO else None


def price_floor_margin(agreement: Agreement, cost: Decimal | None = None) -> Decimal | None:
    """A «Precio mínimo autorizado» as a minimum margin (2026-12-16): ``1 − cost / price``,
    with the line's cost per inventory unit (the quoter) or else the support's DWH cost (the
    validator, whose file prices are not in inventory units). Selling at that margin is
    selling at that price. ``None`` without a cost or a price."""

    price = floor_price(agreement)
    base = cost if cost is not None and cost > ZERO else agreement.dwh_unit_cost
    if price is None or base is None or base <= ZERO:
        return None
    return ONE - base / price


def price_at(cost: Decimal, margin: Decimal | None) -> Decimal | None:
    """``cost / (1 − margin)``, or ``None`` without a usable margin."""

    if margin is None or margin >= ONE:
        return None
    return cost / (ONE - margin)


def _share_from_references(agreement: Agreement) -> tuple[Decimal | None, str]:
    """The share with the cost and list price stored in the support (first templates)."""

    value, cost, listed = (
        agreement.supplier_value,
        agreement.reference_cost,
        agreement.reference_list_price,
    )
    method = agreement.calc_method
    if value is None:
        return None, "el apoyo no tiene valor"
    if method == "pct_costo":
        return value, f"{pct(value)} sobre el costo"
    if method == "pct_precio_lista":
        if cost and listed:
            return value * listed / cost, f"{pct(value)} sobre el precio lista"
        # Without references the list price is taken as the order price: a list price is
        # never below the price sold, so this can only understate the support.
        return value, f"{pct(value)} sobre el precio lista (aproximado al precio del pedido)"
    if not cost:
        return None, "el apoyo no tiene costo de referencia"
    if method == "costo_neto":
        return max(ZERO, ONE - value / cost), f"costo neto pactado {value:,.2f}"
    if method in ("valor_unidad", "valor_precio_lista"):
        return value / cost, f"{value:,.2f} por unidad de costo"
    return None, f"método {method} sin importe por unidad"


def required_margin(agreement: Agreement, reference: Decimal | None) -> Decimal | None:
    """Margin the line must reach with the support: JDH's authorized minimum when the support
    has one (rules v2), else the one agreed, else the product's optimal margin.

    For a % Margen Garantizado the one agreed is the guaranteed margin (BI, 2026-11-18): the
    supplier guarantees it at any price, so a line it covers always reaches it ("pasa
    derecho"), in the quoter and in the order validator.
    """

    for value in (
        agreement.supported_margin_pct,
        agreement.target_margin_pct,
        agreement.min_margin_pct,
        agreement.list_margin_pct,
        reference,
    ):
        if value is not None:
            return value
    return None


def points(value: Decimal) -> str:
    """A fraction of margin as Spanish percentage points (0.005 -> ``0,50``)."""

    return f"{value * 100:.2f}".replace(".", ",")


def reference_margin(
    line: OrderLine, customer: CustomerScope | None, product: ProductInfo | None
) -> tuple[Decimal | None, str | None]:
    """The product's optimal margin for the customer's business-unit list, and its name.

    A known client uses its list (operation center 200 Market Apartadó, Masivo food team,
    Mayoristas channels, else Food service: see ``customer_margin_field``). The channel in
    the file decides only when the client is not in the master.

    Returns:
        tuple[Decimal | None, str | None]: The margin (``None`` when the product has none
        on that list) and its basis (``lista``, ``mayoristas``, ``masivo_food``, ``market``).
    """

    if customer is not None and customer.margin_field:
        field_name = customer.margin_field
        if line.channel and field_name in ("margin_list", "margin_wholesale"):
            # The channel written on the order line wins over the client's majority one.
            field_name = channel_field(line.channel)
        elif field_name == "margin_mass_food" and is_wholesale_channel(line.channel):
            # A wholesale branch of a Masivo food seller's client takes Mayoristas (2026-12-14).
            field_name = "margin_wholesale"
    else:
        channel = line.channel
        if not channel and customer and customer.channels:
            channel = sorted(customer.channels)[0]
        field_name = channel_field(channel)
    basis = BASIS[field_name]
    if product is None:
        return None, basis
    return margin_for(product.margins, field_name), basis


def recognized_support(
    full: Decimal,
    line: OrderLine,
    margin: Decimal,
    optimal: Decimal | None,
    full_support: bool,
    temporary: bool = False,
) -> tuple[Decimal, str | None]:
    """The part of a support the order's discount recomposes, as a fraction of the line's net
    price. Since 2026-12-15 only temporary activities use it; the other supports of the
    suppliers that do not settle at full value go by price (:func:`transferred_support`).

    - **Full value** (Familia, Kimberly: Ajuste de criterios): the whole support.
    - **Discount**: only the discount the order carries, up to the support. The discount of the
      line (``% Dcto``, on the gross price) over the net price is ``d / (1 − d)``; the support
      over the net price is ``full``. And the supplier never pays past the product's optimal
      margin: a margin over it is left at it (or at the line's own margin when that is already
      higher).
    - **Temporary activities** (``actividad_temporal``, 2026-12-14): SIESA carries their discount
      at the foot of the invoice, which is how they are told apart. So for every supplier,
      the full-value ones too, only the discount the line carries counts (from 0 up to the
      activity's value); a line without it gets nothing. The optimal-margin cap stays only
      for the suppliers that do not settle at full value.

    Example: a support of $1.000 on a gross price of $10.000. An order at 6 % off recomposes
    $600 of it; at 12 % off, the whole $1.000; with no discount, nothing.

    Args:
        full (Decimal): The whole support over the net price, ``share × (1 − margin)``.
        line (OrderLine): The order line, with its discount.
        margin (Decimal): The line's margin without the support.
        optimal (Decimal | None): The product's optimal margin for the customer.
        full_support (bool): Whether the supplier settles at full value.
        temporary (bool): Whether the support is a temporary activity.

    Returns:
        tuple[Decimal, str | None]: The fraction recognized and why it is less than ``full``.
    """

    if full <= ZERO or (full_support and not temporary):
        return full, None
    discount = line.discount_pct or ZERO
    given = discount / (ONE - discount) if discount < ONE else full
    recognized = min(full, max(ZERO, given))
    why = None
    if recognized < full:
        why = f"el pedido trae {pct(discount)} de descuento: se reconoce {pct(recognized / full)}"
    if temporary:
        why = f"actividad temporal; {why}" if why else "actividad temporal con su descuento"
    if full_support:
        return recognized, why
    if optimal is not None and margin + recognized > optimal:
        capped = max(ZERO, optimal - margin)
        if capped < recognized:
            recognized = capped
            why = f"se reconoce hasta el margen óptimo {pct(optimal)}"
    return recognized, why


# Methods whose value is a percentage: the customer may get part of it (BI, 2026-12-15).
PERCENT_METHODS = ("pct_costo", "pct_precio_lista")
# Price gaps below this share of the price are rounding, not a support withheld (the same
# tolerance as the settlement's discount points).
PRICE_TOLERANCE = Decimal("0.0001")


def negotiated_price(share: Decimal, listed: Decimal | None) -> Decimal | None:
    """The supported (negotiated) price as a share of the cost, or ``None`` when unknown.

    The list price minus the support (the suggested supported price), as the settlement takes
    it. ``listed`` is the list price over the cost.

    Until 2026-12-17 a support with JDH's authorized minimum used the minimum supported price,
    ``(cost − support) / (1 − minimum)``: any price over it lost the support and any price under
    it fell short of the minimum, so a line passed only at exactly that price (15118, Diversey,
    PV-02635475). The minimum is JDH's margin floor (:func:`required_margin`), not the price the
    supplier negotiated.
    """

    if listed is not None:
        return listed - share
    return None


def transferred_support(
    agreement: Agreement,
    share: Decimal,
    margin: Decimal,
    optimal: Decimal | None,
    cost: Decimal | None = None,
) -> tuple[Decimal, str | None]:
    """The part of a support the customer got, as a fraction of the line's net price.

    For the suppliers that do not settle at full value (BI, 2026-12-15), whatever discount field
    the order carries: the order's net price against the negotiated price (:func:`negotiated_price`)
    tells how much of the support reached the customer.

    - **% supports** (on cost or on list price): the supplier pays the points the customer got,
      as the settlement does: ``% real = % − max(0, negotiated discount − granted discount)``,
      both over the list price at the optimal margin. 30 % negotiated and 28 % given: 28 %.
    - **Money supports** (per unit, net cost, net price): sold above the negotiated price, the
      support of that item is lost.
    - A % Margen Garantizado is paid in full: the supplier guarantees its margin at any price.

    Without a negotiated price (no authorized minimum and no optimal margin) the whole support
    counts.

    Args:
        agreement (Agreement): The support.
        share (Decimal): The supplier's money as a share of the cost (:func:`share_of_cost`).
        margin (Decimal): The line's margin without the support, on its net price.
        optimal (Decimal | None): The product's optimal margin for the customer.
        cost (Decimal | None): The line's own cost when the pesos of the support were taken over
            it (:func:`comparable_cost`). The negotiated price stays the suggested one of the
            supports master, on the support's DWH cost.

    Returns:
        tuple[Decimal, str | None]: The fraction recognized and why it is less than the whole.
    """

    full = share * (ONE - margin)
    method = agreement.calc_method
    if full <= ZERO or margin >= ONE or method == GUARANTEED_METHOD:
        return full, None
    listed = ONE / (ONE - optimal) if optimal is not None and optimal < ONE else None
    negotiated = negotiated_price(share, listed)
    if cost is not None and agreement.dwh_unit_cost is not None:
        on_dwh, _ = share_of_cost(agreement, target=optimal)
        master = negotiated_price(on_dwh, listed) if on_dwh is not None else None
        negotiated = master * agreement.dwh_unit_cost / cost if master is not None else None
    if negotiated is None or negotiated <= ZERO:
        return full, None
    sold = ONE / (ONE - margin)
    over = (sold - negotiated) / negotiated
    if method in PERCENT_METHODS:
        value = agreement.supplier_value
        if listed is None or not value or value <= ZERO:
            return full, None
        gap = max(ZERO, (sold - negotiated) / listed)
        if gap < PRICE_TOLERANCE:
            return full, None
        settled = max(ZERO, value - gap)
        return full * settled / value, (
            f"vendido {pct(over)} por encima del precio apoyado: el cliente recibió "
            f"{pct(settled)} de {pct(value)}"
        )
    if over <= PRICE_TOLERANCE:
        return full, None
    return ZERO, f"vendido {pct(over)} por encima del precio apoyado: se pierde el apoyo"


def check(
    agreement: Agreement,
    line: OrderLine,
    reference: Decimal | None,
    full_support: bool = True,
    negotiation: Decimal = ZERO,
) -> AgreementCheck:
    """Check one applicable agreement against one line.

    Args:
        agreement (Agreement): A support that covers the line on the order day.
        line (OrderLine): The order line; its margin and price are known.
        reference (Decimal | None): The product's margin for the channel of the order.
        full_support (bool): Whether the line's supplier settles its supports at full value;
            otherwise only what reached the customer counts, by price
            (:func:`transferred_support`). Temporary activities count by the discount the line
            carries for every supplier (:func:`recognized_support`).
        negotiation (Decimal): The negotiation threshold (Ajuste de criterios, 2026-12-21),
            for a support whose target takes it (:func:`takes_negotiation`).

    Returns:
        AgreementCheck: ``cumple``, ``no_cumple`` or ``no_evaluable`` with the margins. A line
        sold less than one peso below the price that reaches the target meets it.
    """

    margin = line.margin_pct or ZERO
    if agreement.min_quantity is not None and (line.quantity or ZERO) < agreement.min_quantity:
        return _outcome(
            agreement,
            "no_cumple",
            f"Cantidad pedida {line.quantity or 0} menor a la mínima pactada "
            f"{agreement.min_quantity}",
        )

    method = agreement.calc_method
    if method == "pct_ventas":
        return _outcome(
            agreement,
            "no_evaluable",
            "Rebate sobre ventas: se liquida por periodo, no por pedido",
        )
    if method == "margen_minimo":
        if agreement.min_margin_pct is None:
            return _outcome(
                agreement, "no_evaluable", "La excepción no tiene margen mínimo autorizado"
            )
        return _compare(
            agreement,
            margin,
            agreement.min_margin_pct,
            "Margen del pedido",
            "mínimo autorizado",
        )
    if method == PRICE_FLOOR_METHOD:
        floor = price_floor_margin(agreement)
        price = floor_price(agreement)
        if floor is None or price is None:
            return _outcome(
                agreement,
                "no_evaluable",
                "Sin precio mínimo autorizado o sin costo del producto para compararlo",
            )
        return _compare(
            agreement,
            margin,
            floor,
            "Margen del pedido",
            f"margen al precio mínimo autorizado {price:,.2f} por unidad",
        )
    if method == "puntos_margen":
        base = agreement.list_margin_pct
        if base is None:
            base = reference
        if base is None or agreement.supplier_value is None:
            return _outcome(
                agreement, "no_evaluable", "Sin margen lista para restar los puntos pactados"
            )
        return _compare(
            agreement,
            margin,
            base - agreement.supplier_value,
            "Margen del pedido",
            "mínimo pactado",
        )
    if method not in AMOUNT_METHODS:
        return _outcome(agreement, "no_evaluable", f"Método {method} no evaluable por pedido")

    cost = comparable_cost(agreement, line)
    share, how = share_of_cost(agreement, cost, target=reference, margin=margin)
    if share is None:
        return _outcome(agreement, "no_evaluable", f"No se puede evaluar: {how}")
    required = required_margin(agreement, reference)
    if required is None:
        return _outcome(
            agreement,
            "no_evaluable",
            f"Apoyo de {how}, pero sin margen objetivo para comparar",
        )
    full = share * (ONE - margin)
    temporary = agreement.kind == TEMPORARY_ACTIVITY
    if temporary:
        # SIESA carries the activity as the discount at the foot of the invoice.
        recognized, why = recognized_support(
            full, line, margin, reference, full_support, temporary=True
        )
    elif full_support:
        recognized, why = full, None
    else:
        recognized, why = transferred_support(agreement, share, margin, reference, cost)
    effective = margin + recognized
    what = f"Margen con apoyo ({how}; {why})" if why else f"Margen con apoyo ({how})"
    result = _compare(
        agreement,
        effective,
        required,
        what,
        "objetivo",
        _peso_slack(line, required),
        negotiation if takes_negotiation(agreement) else ZERO,
    )
    if full > ZERO and recognized <= ZERO:
        if temporary and not line.discount_pct:
            # Only the discount the order carries counts, and this one carries none.
            return replace(
                result,
                no_effect=True,
                detail=(
                    "Apoyo sin efecto: el pedido no trae el descuento de la actividad temporal. "
                    f"{result.detail}"
                ),
            )
        if not temporary:
            # Sold above the negotiated price: the customer did not get the support.
            return replace(result, no_effect=True, detail=f"Apoyo sin efecto: {result.detail}")
    if share <= ZERO and method != GUARANTEED_METHOD:
        # A supported cost above today's cost (or a zero value) brings no money: checked and
        # listed, but never the reason a line is released (BI, 2026-11-18). A guaranteed margin
        # that pays nothing is still met: the line is already at or over the guarantee.
        return replace(
            result,
            no_effect=True,
            detail=f"Apoyo sin efecto: aporta $0 ({how}). {result.detail}",
        )
    return result


def _outcome(
    agreement: Agreement,
    outcome: str,
    detail: str,
    effective: Decimal | None = None,
    required: Decimal | None = None,
) -> AgreementCheck:
    return AgreementCheck(
        support_id=agreement.id,
        kind=agreement.kind,
        calc_method=agreement.calc_method,
        program=agreement.program,
        valid_from=agreement.valid_from,
        valid_to=agreement.valid_to,
        needs_review=agreement.status == "pendiente_revision",
        outcome=outcome,
        detail=detail,
        effective_margin_pct=_round(effective),
        required_margin_pct=_round(required),
    )


def _peso_slack(line: OrderLine, required: Decimal) -> Decimal:
    """The margin one peso of the net price is worth: prices go in whole pesos, so a line sold
    less than $1 below the price that reaches its target meets it (PV-02633539 sold 13953 at
    $27.467 against a supported price of $27.467,22, 2026-12-15)."""

    if line.unit_price is None or required >= ONE:
        return ZERO
    net = line.unit_price * (ONE - (line.discount_pct or ZERO))
    return (ONE - required) / net if net > ONE else ZERO


def _compare(
    agreement: Agreement,
    effective: Decimal,
    required: Decimal,
    what: str,
    target: str,
    slack: Decimal = ZERO,
    negotiation: Decimal = ZERO,
) -> AgreementCheck:
    """``effective`` against ``required``. ``negotiation`` is the negotiation threshold a
    target takes (:func:`takes_negotiation`); the detail says when only it reaches the target."""

    alone = (effective + slack).quantize(QUANTUM) >= required.quantize(QUANTUM)
    complies = alone or (effective + slack + negotiation).quantize(QUANTUM) >= required.quantize(
        QUANTUM
    )
    sign = "≥" if complies else "<"
    shown = (
        pct(effective) if alone or not complies else f"{pct(effective)} + {_umbral(negotiation)}"
    )
    return _outcome(
        agreement,
        "cumple" if complies else "no_cumple",
        f"{what} {shown} {sign} {target} {pct(required)}",
        effective,
        required,
    )


def _umbral(negotiation: Decimal) -> str:
    """``umbral de negociación 1,00 punto``."""

    unit = "punto" if negotiation == Decimal("0.01") else "puntos"
    return f"umbral de negociación {points(negotiation)} {unit}"


# JDH exceptions without money that fix a line's floor: no negotiation threshold under them.
JDH_FLOOR_METHODS = ("margen_minimo", PRICE_FLOOR_METHOD)


def takes_negotiation(agreement: Agreement) -> bool:
    """Whether the target of a support takes the negotiation threshold (BI, 2026-12-21), as in
    the quoter: the support's own target or the product's margin. JDH's authorized minimum and
    a guaranteed margin are floors and take none."""

    return agreement.supported_margin_pct is None and agreement.calc_method != GUARANTEED_METHOD


def _gap(item: AgreementCheck) -> Decimal:
    if item.effective_margin_pct is None or item.required_margin_pct is None:
        return Decimal("-Infinity")
    return item.effective_margin_pct - item.required_margin_pct


def _closest(checks: Sequence[AgreementCheck]) -> AgreementCheck:
    """The check nearest to (or furthest above) its target; ``checks`` is never empty."""

    return max(checks, key=_gap)


def decide(
    line: OrderLine,
    agreements: Sequence[Agreement],
    customer: CustomerScope | None,
    product: ProductInfo | None,
    today: date,
    inventory: InventoryInfo | None = None,
    full_support: bool = True,
    negotiation: Decimal = ZERO,
) -> LineResult:
    """Release decision for one line.

    A line is ready when an active agreement covering it on the order date is met, or when
    its margin already reaches the product's margin for the channel, both with the negotiation
    threshold (2026-12-21) where the target takes it. Anything else is left pending for a
    person, with the reason. The file's margin threshold does not act here: it acts on the
    margin of the whole order or of each line (``release_by_margin``). A product with liquor tax is
    flagged, whatever the decision, only when the line does not carry the tax: the ``Vlr. imp.
    IMPTOLIC`` of the file is empty or 0, or the file has no such column.

    The product in the order's warehouse (2026-11-27) decides two cases first: a 100 % margin line
    is releasable when the warehouse has stock, and a line whose warehouse average cost is 0 or 1
    has a free price (its price is not checked).

    Args:
        line (OrderLine): The order line.
        agreements (Sequence[Agreement]): Candidate supports of the line's supplier.
        customer (CustomerScope | None): The client in the master, if known.
        product (ProductInfo | None): The product in the master, if known.
        today (date): Day used when the file carries no order date.
        inventory (InventoryInfo | None): The product in the line's warehouse, if read.
        full_support (bool): Whether the line's supplier settles its supports at full value
            (Ajuste de criterios, 2026-12-14); otherwise a support counts only for the discount
            the order carries (:func:`recognized_support`).
        negotiation (Decimal): «Umbral de negociación» of Ajuste de criterios, as a fraction
            (0.01 is 1 point): the product's margin and a support's own target take it, as in
            the quoter (BI, 2026-12-21). JDH's floors and a guaranteed margin do not.

    Returns:
        LineResult: Status, reason, the margins of the deciding check and every check.
    """

    reference, basis = reference_margin(line, customer, product)
    if product is not None and product.category and line.category is None:
        # The file has no category: the products master's says which category exception applies.
        line = replace(line, category=product.category)
    # An activity that ended is not looked at (BI, 2026-12-21): the line is a normal product.
    ended = [item for item in agreements if expired_activity(item, line, customer, today)]
    if ended:
        agreements = [item for item in agreements if item not in ended]
    result = _decide(
        line, agreements, customer, reference, basis, today, inventory, full_support, negotiation
    )
    owed = product.liquor_tax if product and product.liquor_tax and product.liquor_tax > 0 else None
    carried = line.liquor_tax_value is not None and line.liquor_tax_value > 0
    tax = owed if owed is not None and not carried else None
    result = replace(
        result,
        margin_basis=basis if reference is not None else None,
        liquor_tax=tax is not None,
        liquor_tax_amount=tax,
        inventory_cost=inventory.cost if inventory else None,
        inventory_stock=inventory.stock if inventory else None,
        inventory_date=inventory.snapshot_date if inventory else None,
        expired_activity=bool(ended),
    )
    if tax is not None and result.status == vocabulary.READY:
        # A line that meets its margin but lacks the liquor tax is held back: the order cannot
        # go out without the tax. Lines pending for another reason keep that reason.
        return replace(
            result,
            status=vocabulary.PENDING,
            reason="falta_impuesto_licor",
            detail=(
                f"Falta el impuesto al licor: el producto lo tiene y la línea no lo trae "
                f"(debería traer {_money(tax)} por unidad). {result.detail}"
            ),
        )
    return result


def _money(value: Decimal) -> str:
    """A Colombian peso amount: 6911 becomes ``$6.911``."""

    return f"${value:,.0f}".replace(",", ".")


def _decide(
    line: OrderLine,
    agreements: Sequence[Agreement],
    customer: CustomerScope | None,
    reference: Decimal | None,
    basis: str | None,
    today: date,
    inventory: InventoryInfo | None = None,
    full_support: bool = True,
    negotiation: Decimal = ZERO,
) -> LineResult:
    if line.supplier_code is None or line.margin_pct is None or line.unit_price is None:
        missing = [
            name
            for name, value in (
                ("proveedor", line.supplier_code),
                ("precio", line.unit_price),
                ("margen", line.margin_pct),
            )
            if value is None
        ]
        return LineResult(
            status=vocabulary.PENDING,
            reason="datos_incompletos",
            detail="; ".join((f"Falta {', '.join(missing)} en el archivo", *line.problems)),
        )

    warehouse = line.warehouse or "del pedido"
    if is_full_margin(line):
        if inventory is not None and _stocked(inventory.stock):
            # 2026-11-27: with stock in the order's warehouse the line is releasable.
            return LineResult(
                status=vocabulary.READY,
                reason=STOCKED_FULL_MARGIN,
                detail=(
                    f"Margen {pct(line.margin_pct)} con existencias en la bodega {warehouse} "
                    f"({_quantity(inventory.stock)}): se puede liberar"
                ),
                effective_margin_pct=_round(line.margin_pct),
            )
        # A 100 % margin is a line with no cost in the order, not a profitable one, and it would
        # carry the margin of the whole order: only a person releases it (see release_basis).
        stock = (
            f"sin existencias en la bodega {warehouse}"
            if inventory is not None
            else f"sin inventario de la referencia en la bodega {warehouse}"
        )
        return LineResult(
            status=vocabulary.PENDING,
            reason=FULL_MARGIN,
            detail=(
                f"Margen {pct(line.margin_pct)}, revisar: la línea no trae costo y está {stock}. "
                "El pedido solo se libera con aprobación manual"
            ),
            effective_margin_pct=_round(line.margin_pct),
        )

    if inventory is not None and is_placeholder_cost(inventory.cost):
        # 2026-11-27: a product at 0 or 1 in the warehouse has no price to check.
        return LineResult(
            status=vocabulary.READY,
            reason=FREE_PRICE,
            detail=(
                f"Costo promedio {_money(inventory.cost)} en la bodega {warehouse}: precio libre, "  # type: ignore[arg-type]
                "no se valida el precio de venta"
            ),
            effective_margin_pct=_round(line.margin_pct),
        )

    day = line.order_date or today
    # A temporary activity is measured on the day of the validation (BI, 2026-12-15): an order
    # released after the activity ended is billed with a discount nobody pays back.
    scopes = [
        (item, scope_of(item, line, customer, today if _temporary(item) else day))
        for item in agreements
    ]
    held = badly_set_discount(line, scopes, today)
    by_category = [
        item for item, scope in scopes if scope == APPLIES and item.calc_method == CATEGORY_METHOD
    ]
    applicable = most_specific(
        (
            item
            for item, scope in scopes
            if scope == APPLIES and item.calc_method != CATEGORY_METHOD
        ),
        agreement_level,
    )
    out_of_date = [
        item
        for item, scope in scopes
        if scope == OUT_OF_DATE and item.calc_method != CATEGORY_METHOD
    ]
    checks = tuple(check(item, line, reference, full_support, negotiation) for item in applicable)
    label = _BASIS_LABEL.get(basis or "", "margen del producto")

    if held is not None:
        # No other support releases it: the discount was set without an activity to back it.
        return LineResult(
            status=vocabulary.PENDING,
            reason=BADLY_SET_DISCOUNT,
            detail=held,
            effective_margin_pct=_round(line.margin_pct),
            required_margin_pct=_round(reference),
            checks=checks,
        )

    floor = category_floor(by_category)
    if floor is not None:
        return _by_category(line, floor, checks)

    # A support without effect ($0) never releases a line: the line stands on its own margin.
    effective_checks = [item for item in checks if not item.no_effect]
    active_ok = [
        item for item in effective_checks if item.outcome == "cumple" and not item.needs_review
    ]
    if active_ok:
        best = _closest(active_ok)
        return _result(vocabulary.READY, "cumple_con_apoyo", best.detail, best, checks)

    # One point under the product's margin passes at once, as in the quoter (2026-12-21), unless
    # a JDH exception without money fixes the line's floor (its minimum margin or price).
    jdh_floor = any(item.calc_method in JDH_FLOOR_METHODS for item in effective_checks)
    slack = ZERO if jdh_floor else negotiation
    if reference is not None and (line.margin_pct + slack).quantize(QUANTUM) >= reference.quantize(
        QUANTUM
    ):
        within = line.margin_pct.quantize(QUANTUM) < reference.quantize(QUANTUM)
        shown = f"{pct(line.margin_pct)} + {_umbral(slack)}" if within else pct(line.margin_pct)
        return LineResult(
            status=vocabulary.READY,
            reason="cumple_margen_lista",
            detail=f"Margen del pedido {shown} ≥ {label} {pct(reference)}",
            effective_margin_pct=_round(line.margin_pct),
            required_margin_pct=_round(reference),
            checks=checks,
        )

    in_review = [item for item in effective_checks if item.outcome == "cumple"]
    if in_review:
        best = _closest(in_review)
        detail = f"{best.detail}, pero el apoyo está pendiente de revisión"
        return _result(vocabulary.PENDING, "acuerdo_en_revision", detail, best, checks)

    # Below its own margin, a support without effect does not bring it there either.
    failed = [item for item in checks if item.outcome == "no_cumple" or item.no_effect]
    if failed:
        best = _closest(failed)
        return _result(vocabulary.PENDING, "no_cumple_acuerdo", best.detail, best, checks)

    if checks:
        first = checks[0]
        return _result(vocabulary.PENDING, "acuerdo_no_evaluable", first.detail, first, checks)

    if out_of_date:
        latest = max(out_of_date, key=lambda item: item.valid_to or item.valid_from or day)
        window = f"{latest.valid_from or 'sin inicio'} a {latest.valid_to or 'sin fin'}"
        return LineResult(
            status=vocabulary.PENDING,
            reason="acuerdo_vencido",
            detail=f"Hay un apoyo para la línea, pero rige de {window}",
            support_id=latest.id,
        )

    detail = "No hay apoyo registrado para este cliente, referencia y proveedor"
    if reference is not None:
        detail += f"; margen del pedido {pct(line.margin_pct)} < {label} {pct(reference)}"
    else:
        detail += "; el producto no tiene margen definido para este canal"
    return LineResult(
        status=vocabulary.PENDING,
        reason="sin_acuerdo",
        detail=detail,
        effective_margin_pct=_round(line.margin_pct),
        required_margin_pct=_round(reference),
    )


def category_floor(agreements: Sequence[Agreement]) -> Agreement | None:
    """The margin exception by category that sets a line's floor: among the ones in force for
    the customer and the product's category (not in review, with a margin), the most specific
    customer level and then the lowest margin."""

    usable = [
        item
        for item in agreements
        if item.calc_method == CATEGORY_METHOD
        and item.status != "pendiente_revision"
        and item.min_margin_pct is not None
    ]
    if not usable:
        return None
    top = max(agreement_level(item) for item in usable)
    return min(
        (item for item in usable if agreement_level(item) == top),
        key=lambda item: item.min_margin_pct,  # type: ignore[arg-type, return-value]
    )


def _by_category(
    line: OrderLine, exception: Agreement, checks: tuple[AgreementCheck, ...]
) -> LineResult:
    """A line covered by a margin exception by category (2026-12-16): the exception is its
    minimum margin, whatever the product's or a support's. The line's margin counts the money
    of a support with money that decided it (not in review); otherwise it is the file's.
    """

    floor = exception.min_margin_pct
    assert floor is not None  # category_floor only returns exceptions with a margin
    with_money = [
        item.effective_margin_pct
        for item in checks
        if item.calc_method in AMOUNT_METHODS
        and not item.needs_review
        and not item.no_effect
        and item.outcome in ("cumple", "no_cumple")
        and item.effective_margin_pct is not None
    ]
    margin = max(with_money) if with_money else line.margin_pct
    assert margin is not None  # _decide returns earlier without a margin
    what = "Margen del pedido con apoyo" if with_money else "Margen del pedido"
    target = f"mínimo por categoría {exception.product_category}"
    found = _compare(exception, margin, floor, what, target, _peso_slack(line, floor))
    all_checks = (*checks, found)
    if found.outcome == "cumple":
        return _result(vocabulary.READY, "cumple_con_apoyo", found.detail, found, all_checks)
    return _result(vocabulary.PENDING, "no_cumple_acuerdo", found.detail, found, all_checks)


def _result(
    status: str,
    reason: str,
    detail: str,
    best: AgreementCheck,
    checks: tuple[AgreementCheck, ...],
) -> LineResult:
    return LineResult(
        status=status,
        reason=reason,
        detail=detail,
        support_id=best.support_id,
        effective_margin_pct=best.effective_margin_pct,
        required_margin_pct=best.required_margin_pct,
        checks=checks,
    )


def is_full_margin(line: OrderLine) -> bool:
    """Whether a line comes with a 100 % margin (or more): it carries no cost."""

    return line.margin_pct is not None and line.margin_pct >= ONE


def warehouse_key(value: str | None) -> str:
    """A warehouse code as the inventory keys it (``mde1 `` is ``MDE1``)."""

    return " ".join((value or "").upper().split())


def seller_key(value: str | None) -> str:
    """A salesperson's name as the reps master and the file are matched: upper case, spaces
    collapsed, no accents (``Muñoz  Ruíz`` is ``MUNOZ RUIZ``)."""

    plain = unicodedata.normalize("NFKD", value or "")
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).upper().split())


def inventory_key(line: OrderLine) -> tuple[str, str] | None:
    """``(sku, WAREHOUSE)`` of a line, to find it in the inventory; `None` without either."""

    sku, warehouse = (line.sku or "").strip(), warehouse_key(line.warehouse)
    return (sku, warehouse) if sku and warehouse else None


def _stocked(stock: Decimal | None) -> bool:
    return stock is not None and stock > ZERO


def _quantity(value: Decimal | None) -> str:
    """Units in Spanish: 1250.5 becomes ``1.250,5 unidades``."""

    number = f"{(value or ZERO).normalize():,f}".replace(",", "_").replace(".", ",")
    return f"{number.replace('_', '.')} unidades"


def is_placeholder_cost(cost: Decimal | None) -> bool:
    """A warehouse average cost of 0 or 1 (up to one peso): SIESA's placeholder, not a cost."""

    return cost is not None and ZERO <= cost <= ONE


def holds_full_margin(line: OrderLine, result: LineResult) -> bool:
    """A 100 % margin line that only a person releases: its warehouse had no stock when it was
    validated, or its stock was not read (files validated before 2026-11-27)."""

    return is_full_margin(line) and not _stocked(result.inventory_stock)


def file_cost(line: OrderLine) -> Decimal | None:
    """The unit cost SIESA margined the line with: ``price x (1 − discount) x (1 − margin)``.

    The report's margin is taken on the price net of the discount at the foot of the invoice
    (a line at 74.924 with 15 % off and 5,12 % margin is a cost of 60.422, the warehouse's).
    ``None`` without a price or a margin, or at a 100 % margin.
    """

    if line.unit_price is None or line.margin_pct is None or is_full_margin(line):
        return None
    net = line.unit_price * (ONE - (line.discount_pct or ZERO))
    return (net * (ONE - line.margin_pct)).quantize(Decimal("0.01"))


def cost_differs(line: OrderLine, result: LineResult) -> bool:
    """Whether the cost the file implies is more than 1 % off the warehouse's average cost: the
    order was margined with another cost (a stale one, another unit, a discount the file does not
    carry). Only informs."""

    implied = file_cost(line)
    cost = result.inventory_cost
    if implied is None or cost is None or is_placeholder_cost(cost):
        return False
    return abs(implied - cost) > cost * COST_TOLERANCE


def order_discount(lines: Iterable[OrderLine]) -> Decimal | None:
    """The average discount of an order, weighted by value over the lines that carry one."""

    value = weighted = ZERO
    for line in lines:
        if line.discount_pct is None or line.unit_price is None or line.quantity is None:
            continue
        amount = line.unit_price * line.quantity
        if amount <= ZERO:
            continue
        value += amount
        weighted += amount * line.discount_pct
    return _round(weighted / value) if value else None


def _amount(line: OrderLine) -> Decimal | None:
    """Net sales of a line that carries a cost, or `None` when it cannot be weighted.

    Net of the discount at the foot of the invoice (BI, 2026-12-15): SIESA's margin is taken on
    the net price, so ``1 − Σ cost / Σ net sales`` weights each margin by its net sales.
    """

    if line.unit_price is None or line.quantity is None or line.margin_pct is None:
        return None
    amount = line.unit_price * (ONE - (line.discount_pct or ZERO)) * line.quantity
    return None if amount <= ZERO or is_full_margin(line) else amount


def line_margin(line: OrderLine, result: LineResult) -> Decimal | None:
    """The margin a line brings to its order: with its support when one decided it.

    The file gives each line's margin without the supplier's money. When an active support
    with money for the line (cost, net cost, per unit, net price, list price) decided it, met or
    not, the line's margin is the one with that support: a line at 1 % that the support brings
    to 22 % counts as 22 %. A support pending review, out of date or not evaluable does not
    count; neither do minimum-margin exceptions, which bring no money.
    """

    if line.margin_pct is None:
        return None
    if result.support_id is not None and result.effective_margin_pct is not None:
        deciding = next(
            (item for item in result.checks if item.support_id == result.support_id), None
        )
        if (
            deciding is not None
            and not deciding.needs_review
            and deciding.outcome in ("cumple", "no_cumple")
            and deciding.calc_method in AMOUNT_METHODS
        ):
            return result.effective_margin_pct
    return line.margin_pct


def points_below_target(line: OrderLine, result: LineResult) -> Decimal | None:
    """How far a line's margin (with its support) falls below its target; `None` when not below."""

    margin = line_margin(line, result)
    if margin is None or result.required_margin_pct is None or is_full_margin(line):
        return None
    gap = (result.required_margin_pct - margin).quantize(QUANTUM)
    return gap if gap > ZERO else None


def _far_below(line: OrderLine, result: LineResult, policy: OrderPolicy) -> bool:
    """A pending line further below its target than the policy tolerates."""

    if result.status == vocabulary.READY:
        return False
    gap = points_below_target(line, result)
    return gap is not None and gap > policy.max_points_below_target.quantize(QUANTUM)


def order_margins(
    lines: Iterable[tuple[OrderLine, LineResult]],
) -> tuple[Decimal | None, Decimal | None]:
    """General margin of an order and its target, weighted by net sales.

    ``1 - sum(cost) / sum(net sales)`` with each line's cost taken as ``net price x quantity x
    (1 - margin)`` is the weighted average of the line margins (:func:`_amount`), each one with
    its support when a support decided the line (:func:`line_margin`). Lines with no price,
    quantity or margin, lines that carry no cost (100 % margin) and lines at a free price (cost 0
    or 1, 2026-11-27) are left out. The target is weighted the same way over the lines that have
    one.

    Returns:
        tuple[Decimal | None, Decimal | None]: The order margin and the weighted target;
        ``None`` when no line allows computing them.
    """

    sales = weighted = target_sales = target_weighted = ZERO
    for line, result in lines:
        amount = _amount(line)
        margin = line_margin(line, result)
        if amount is None or margin is None or result.reason == FREE_PRICE:
            continue
        sales += amount
        weighted += amount * margin
        if result.required_margin_pct is not None:
            target_sales += amount
            target_weighted += amount * result.required_margin_pct
    if sales == ZERO:
        return None, None
    return (
        _round(weighted / sales),
        _round(target_weighted / target_sales) if target_sales else None,
    )


def file_margin(lines: Iterable[tuple[OrderLine, LineResult]]) -> Decimal | None:
    """The order's margin as SIESA gives it, without any support («Margen PV», 2026-12-14).

    Weighted by amount over the same lines as :func:`order_margins`, so it sits next to the
    recomposed margin: lines without price, quantity or margin, at a 100 % margin or at a free
    price are left out.
    """

    sales = weighted = ZERO
    for line, result in lines:
        amount = _amount(line)
        if amount is None or line.margin_pct is None or result.reason == FREE_PRICE:
            continue
        sales += amount
        weighted += amount * line.margin_pct
    return _round(weighted / sales) if sales else None


def line_alerts(
    line: OrderLine, result: LineResult, policy: OrderPolicy = DEFAULT_POLICY
) -> tuple[str, ...]:
    """The alert codes of one line (see :data:`vocabulary.ALERTS`)."""

    codes = []
    if holds_full_margin(line, result):
        codes.append(FULL_MARGIN)
    if _far_below(line, result, policy):
        codes.append("bajo_objetivo")
    if result.liquor_tax:
        codes.append("falta_impuesto_licor")
    if cost_differs(line, result):
        codes.append(COST_MISMATCH)
    return tuple(codes)


def order_alerts(
    items: Sequence[tuple[OrderLine, LineResult]], policy: OrderPolicy = DEFAULT_POLICY
) -> tuple[OrderAlert, ...]:
    """The warnings of an order, each with the rows behind it."""

    rows: dict[str, list[int]] = {}
    for line, result in items:
        for code in line_alerts(line, result, policy):
            rows.setdefault(code, []).append(line.row_number)
    points_text = points(policy.max_points_below_target)
    messages = {
        FULL_MARGIN: (
            "Margen 100 %, revisar: hay productos sin costo; el pedido solo se libera con "
            "aprobación manual (inflarían el margen acumulado del pedido)"
        ),
        "bajo_objetivo": (
            f"Hay productos a más de {points_text} puntos por debajo de su margen objetivo: el "
            "pedido no se libera por su margen"
        ),
        "falta_impuesto_licor": (
            "Hay productos con impuesto al licor que la línea no trae: el pedido no se libera por "
            "su margen"
        ),
        COST_MISMATCH: (
            "Hay productos cuyo costo en el pedido (precio menos descuento, al margen del archivo) "
            "no es el costo promedio de su bodega: revisa con qué costo se marginó. Solo informa"
        ),
    }
    return tuple(
        OrderAlert(code=code, message=messages[code], row_numbers=tuple(rows[code]))
        for code in vocabulary.ALERTS
        if code in rows
    )


def line_sort_key(line: OrderLine, result: LineResult) -> tuple[int, int, Decimal, int]:
    """Lines needing attention first: no support, then margin from lowest to highest."""

    margin = line.margin_pct if line.margin_pct is not None else Decimal("Infinity")
    return (
        0 if result.reason == "sin_acuerdo" else 1,
        0 if line.margin_pct is not None else 1,
        margin,
        line.row_number,
    )


def order_status(statuses: Iterable[str]) -> str:
    """An order is ready for release only when every one of its lines is."""

    return (
        vocabulary.READY
        if all(status == vocabulary.READY for status in statuses)
        else vocabulary.PENDING
    )


def by_supplier(agreements: Iterable[Agreement]) -> Mapping[str | None, list[Agreement]]:
    """Group agreements by commercial supplier code (``None`` for supplier-less ones)."""

    grouped: dict[str | None, list[Agreement]] = {}
    for item in agreements:
        grouped.setdefault(item.supplier_code, []).append(item)
    return grouped


# Reasons of a line that is pending only because its margin falls short.
_SHORT_REASONS = ("sin_acuerdo", "no_cumple_acuerdo")
RELEASE_LINES = "lineas"
RELEASE_ORDER_MARGIN = "margen"
RELEASE_ITEM_THRESHOLD = "umbral_item"
RELEASE_TOLERANCE = "tolerancia"
RELEASE_MANUAL = "manual"

# Where a file's margin threshold acts (2026-12-16), one or the other: the margin of each
# order (``pedido``, as before) or the margin of each line (``item``).
SCOPE_ORDER = "pedido"
SCOPE_ITEM = "item"
THRESHOLD_SCOPES = (SCOPE_ORDER, SCOPE_ITEM)


def line_meets_with_threshold(
    line: OrderLine,
    result: LineResult,
    threshold: Decimal,
    policy: OrderPolicy = DEFAULT_POLICY,
) -> bool:
    """Whether a line pending only for its margin reaches its target with the item threshold.

    ``line margin (with its support) + threshold >= line target``, for a line no further than
    ``policy.max_points_below_target`` (4 points) below its target (BI, 2026-12-16: that limit
    stays), that carries the liquor tax it owes and has a cost.
    """

    if threshold <= ZERO or result.status == vocabulary.READY:
        return False
    if result.reason not in _SHORT_REASONS or result.required_margin_pct is None:
        return False
    if result.liquor_tax or holds_full_margin(line, result) or _amount(line) is None:
        return False
    if _far_below(line, result, policy):
        return False
    margin = line_margin(line, result)
    if margin is None:
        return False
    return (margin + threshold).quantize(QUANTUM) >= result.required_margin_pct.quantize(QUANTUM)


def release_by_margin(
    items: Iterable[tuple[OrderLine, LineResult]],
    threshold: Decimal,
    policy: OrderPolicy = DEFAULT_POLICY,
    scope: str = SCOPE_ORDER,
) -> str | None:
    """Whether the margin releases an order pending only for its margin.

    Over the order margin with supports (:func:`order_margins`):

    - ``margen``: ``order margin + threshold >= order target`` with ``scope`` ``pedido``; with
      ``item`` the order margin alone (0 is the margin alone, always checked first).
    - ``umbral_item`` (``scope`` ``item``): the order margin alone falls short, and every line
      below its target reaches it with the threshold (:func:`line_meets_with_threshold`).
    - ``tolerancia``: the order margin alone reaches ``policy.tolerance_min_order_margin`` (18 %)
      and at most ``policy.tolerance_max_lines`` (2) lines are below their target (with ``item``,
      the lines the threshold does not bring to their target).

    None rescues an order with a line pending for another reason (incomplete data, a support in
    review or out of date, not evaluable), with no margin to compare with, without the liquor tax
    it owes, with a 100 % margin, or with a line further than ``policy.max_points_below_target``
    (4 points) below its target: those need a person.

    Args:
        items (Iterable[tuple[OrderLine, LineResult]]): The lines of one order.
        threshold (Decimal): Margin points, as a fraction (0.005 = 0,5 points).
        policy (OrderPolicy): The order-level limits.
        scope (str): :data:`SCOPE_ORDER` or :data:`SCOPE_ITEM`.

    Returns:
        str | None: :data:`RELEASE_ORDER_MARGIN`, :data:`RELEASE_ITEM_THRESHOLD`,
        :data:`RELEASE_TOLERANCE` or ``None``.
    """

    pairs = list(items)
    if threshold < ZERO or not pairs:
        return None
    by_item = scope == SCOPE_ITEM
    short = rescued = 0
    for line, result in pairs:
        if result.liquor_tax or holds_full_margin(line, result):
            # No margin makes up for these: only a person can release the order.
            return None
        if result.status == vocabulary.READY:
            continue
        if result.reason not in _SHORT_REASONS or result.required_margin_pct is None:
            return None
        if _amount(line) is None or _far_below(line, result, policy):
            return None
        if by_item and line_meets_with_threshold(line, result, threshold, policy):
            rescued += 1
            continue
        short += 1
    margin, required = order_margins(pairs)
    if margin is None or required is None:
        return None
    added = ZERO if by_item else threshold
    if (margin + added).quantize(QUANTUM) >= required.quantize(QUANTUM):
        return RELEASE_ORDER_MARGIN
    if by_item and short == 0 and rescued > 0:
        return RELEASE_ITEM_THRESHOLD
    if 0 < short <= policy.tolerance_max_lines and margin.quantize(
        QUANTUM
    ) >= policy.tolerance_min_order_margin.quantize(QUANTUM):
        return RELEASE_TOLERANCE
    return None


def release_basis(
    items: Sequence[tuple[OrderLine, LineResult]],
    approved: bool,
    threshold: Decimal,
    policy: OrderPolicy = DEFAULT_POLICY,
    scope: str = SCOPE_ORDER,
) -> str | None:
    """Why an order is ready: ``manual``, all its ``lineas``, its ``margen``, the threshold of
    each line (``umbral_item``) or ``tolerancia``.

    An order with a 100 % margin product and no stock of it in the warehouse is only ready with a
    manual approval: neither its lines nor its margin release it. With stock the line is ready
    (2026-11-27) and the order goes on as any other.
    """

    if approved:
        return RELEASE_MANUAL
    if any(holds_full_margin(line, result) for line, result in items):
        return None
    if order_status(result.status for _, result in items) == vocabulary.READY:
        return RELEASE_LINES
    return release_by_margin(items, threshold, policy, scope)


def needs_threshold(margin: Decimal | None, required: Decimal | None) -> bool:
    """Whether an order's margin falls short of its target, so only the threshold can release it."""

    if margin is None or required is None:
        return False
    return margin.quantize(QUANTUM) < required.quantize(QUANTUM)


def summarize_batch(
    items: Iterable[tuple[OrderLine, LineResult]],
    approved: Collection[str] = (),
    threshold: Decimal = ZERO,
    policy: OrderPolicy = DEFAULT_POLICY,
    scope: str = SCOPE_ORDER,
) -> tuple[int, int, int, int, int]:
    """Counts of a batch: lines, orders, ready lines, ready orders and released orders.

    An order a person marked (``approved``) is released and counts only there. Any other order
    is ready when all its lines are or when its margin releases it (see :func:`release_basis`).
    Its lines keep their own status either way.
    """

    orders: dict[str, list[tuple[OrderLine, LineResult]]] = {}
    for line, result in items:
        orders.setdefault(line.document, []).append((line, result))
    line_count = sum(len(pairs) for pairs in orders.values())
    ready_lines = sum(
        1 for pairs in orders.values() for _, result in pairs if result.status == vocabulary.READY
    )
    released_orders = sum(1 for document in orders if document in approved)
    ready_orders = sum(
        1
        for document, pairs in orders.items()
        if document not in approved
        and release_basis(pairs, False, threshold, policy, scope) is not None
    )
    return line_count, len(orders), ready_lines, ready_orders, released_orders
