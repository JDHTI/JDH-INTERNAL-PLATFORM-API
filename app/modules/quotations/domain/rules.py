"""How a quotation line is priced: margins, the support it carries and the general rule.

::

    support per unit    = share of the support on cost x cost
    margin              = (price - cost) / price
    margin with support = (price - (cost - support)) / price
    minimum margin      = target margin - allowed points
    minimum price       = (cost - support) / (1 - minimum margin)

Supports are matched exactly as the retained orders validator does
(:func:`app.modules.order_validation.domain.rules.scope_of`), with the customer and the SKU and
no warehouse or quantity: a quotation has neither.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Any
from uuid import UUID

from app.modules.commercial_masters.domain.margins import (
    channel_field,
    customer_margin_field,
    margin_for,
)
from app.modules.commercial_masters.domain.products import is_service, pack_units
from app.modules.order_validation.domain.entities import Agreement, CustomerScope, OrderLine
from app.modules.order_validation.domain.rules import (
    AMOUNT_METHODS,
    APPLIES,
    BASIS,
    GENERAL_LEVEL,
    LEVEL_LABELS,
    agreement_level,
    category_floor,
    floor_price,
    pct,
    price_floor_margin,
    required_margin,
    scope_of,
    share_of_cost,
)
from app.modules.quotations.domain import pricing, vocabulary
from app.modules.quotations.domain.entities import (
    AppliedSupport,
    Branch,
    CategoryException,
    CostInfo,
    CustomerContext,
    ItemInfo,
    LastSale,
    ListPrice,
    ProductMaster,
    QuotationLine,
    QuotationPolicy,
    SupportCandidate,
    SupportOption,
    ValueTaxKey,
)
from app.modules.supplier_supports.domain.pricing import GUARANTEED_METHOD
from app.modules.supplier_supports.domain.vocabulary import PRICE_FLOOR_METHOD

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
MONEY = Decimal("0.0001")
PESO = Decimal(1)
RATIO = Decimal("0.000001")
_TARGET_METHODS = ("margen_minimo", "puntos_margen", PRICE_FLOOR_METHOD)
_LOCAL_SKU = re.compile(rf"^{re.escape(vocabulary.LOCAL_SKU_PREFIX)}([0-9]+)$", re.IGNORECASE)


def money(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(MONEY, rounding=ROUND_HALF_UP)


def ratio(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(RATIO, rounding=ROUND_HALF_UP)


def margin(price: Decimal | None, cost: Decimal | None, support: Decimal = ZERO) -> Decimal | None:
    """``(price - (cost - support)) / price``; ``None`` without a positive price or a cost."""

    if price is None or cost is None or price <= 0:
        return None
    return ratio((price - (cost - support)) / price)


def variation(new_price: Decimal | None, last_price: Decimal | None) -> Decimal | None:
    """``new / last - 1``."""

    if new_price is None or last_price is None or last_price <= 0:
        return None
    return ratio(new_price / last_price - ONE)


def cost_factor(policy: QuotationPolicy, family: str) -> Decimal:
    """The factor on the cost of a list family: module ``ajuste-costos``'s, else the
    code's."""

    found = policy.cost_factors.get(family)
    return found if found is not None else pricing.COST_FACTOR.get(family, ONE)


def minimum_margin(target: Decimal | None, policy: QuotationPolicy) -> Decimal | None:
    return None if target is None else ratio(target - policy.max_points_below_target)


def minimum_price(
    cost: Decimal | None, support: Decimal, floor_margin: Decimal | None
) -> Decimal | None:
    """Lowest price in whole pesos whose margin with support reaches ``floor_margin``."""

    if cost is None or floor_margin is None or floor_margin >= ONE:
        return None
    price = (cost - support) / (ONE - floor_margin)
    if price <= 0:
        return ZERO
    return price.quantize(PESO, rounding=ROUND_UP)


def price_at_margin(
    cost: Decimal | None, support: Decimal, target: Decimal | None, family: str
) -> Decimal | None:
    """``(cost - support) / (1 - target)`` in whole pesos, rounded up (2026-11-25): the margin
    is never under ``target``. ``family`` is kept for the callers; every family rounds up."""

    del family
    if cost is None or target is None or target >= ONE:
        return None
    price = (cost - support) / (ONE - target)
    if price <= 0:
        return None
    return pricing.price_from_margin(price)


def supported_price(
    cost: Decimal | None,
    support: Decimal,
    target: Decimal | None,
    family: str,
    calc_method: str | None = None,
    fixed: bool = False,
) -> Decimal | None:
    """Precio Apoyado Sugerido (rules v2): the list price minus the supplier's money.

    The list price is the cost at ``target`` and the customer keeps exactly the support:
    ``cost / (1 − target) − support``. Without money (a margin exception) it is the price at
    ``target``. A % Margen Garantizado without the supplier's minimum is the list price
    itself: the supplier tops the margin up to the guaranteed one at whatever price. With it
    (``fixed``, 2026-11-23) its money is known and it is the list price minus it.
    """

    if cost is None or target is None or target >= ONE:
        return None
    if calc_method == GUARANTEED_METHOD and not fixed:
        return price_at_margin(cost, ZERO, target, family)
    if not support:
        return price_at_margin(cost, support, target, family)
    price = cost / (ONE - target) - support
    if price <= 0:
        return None
    return pricing.price_from_margin(price)


def _list_target(agreement: Agreement, product_target: Decimal | None) -> Decimal | None:
    """The margin the list price is set at: the support's own target, else the product's.

    JDH's authorized minimum (``supported_margin_pct``) is a floor, never the target; so is a
    guaranteed margin, whose list price is the product's.
    """

    if agreement.calc_method == GUARANTEED_METHOD:
        return product_target
    return required_margin(replace(agreement, supported_margin_pct=None), product_target)


def price_for_margin(line: QuotationLine, target: Decimal, family: str) -> Decimal | None:
    """The price that gives ``line`` the margin ``target`` (with its support).

    Never under the line's minimum when the margin asked for meets the rule: rounding to the
    peso must not turn a valid margin into one below the minimum.
    """

    guaranteed = line.support is not None and line.support.open_guarantee
    # A guaranteed margin with no supplier minimum is never below its margin: the price for a
    # target is the one at it.
    amount = ZERO if guaranteed else line.support_amount
    price = price_at_margin(line.cost, amount, target, family)
    if price is None:
        return None
    floor = line.min_margin_pct
    if floor is not None and target >= floor and line.min_price is not None:
        price = max(price, line.min_price)
    return price


def compliance(line: QuotationLine) -> str | None:
    """How a new price stands against the rule; ``None`` without a new price.

    A local product (not in SIESA) has no cost and never reaches the files: the rule does
    not judge it, so it is ``None`` too.
    """

    if line.new_price is None or line.is_local:
        return None
    if line.cost is None:
        return vocabulary.NO_COST
    if line.min_margin_pct is None:
        return vocabulary.NO_TARGET
    reached = line.new_margin_with_support_pct
    if reached is not None and reached.quantize(RATIO) >= line.min_margin_pct.quantize(RATIO):
        return vocabulary.MEETS
    return vocabulary.BELOW_MINIMUM


# ------------------------------------------------------------------ customer


def _majority(values: Iterable[str | None]) -> tuple[str | None, bool]:
    """Most common non-empty value and whether there was more than one.

    A tie goes to the value seen first (the branches come by branch id), no longer to the
    lowest code (2026-12-04): with one services branch (0257 SERVICIOS JDH) and one with a
    salesperson, 0257 won every tie.
    """

    counts = Counter(value for value in values if value)
    if not counts:
        return None, False
    return counts.most_common(1)[0][0], len(counts) > 1


def visible_branches(
    branches: Sequence[Branch], seller_scope: Sequence[str] | None, internal: frozenset[str]
) -> list[Branch]:
    """The branches that decide a customer's context (2026-12-04, Daniel).

    The unit of visibility is the branch–seller pair (``cod_vendedor`` of the branch):
    - a restricted person (``seller_scope``, a salesperson or a coordinator's team) gets only
      the branches of those codes, never one of the company's own accounts (``internal``);
    - everyone else (BI, directors, administrators) gets every branch but those of the
      company's own accounts, unless the customer has only those.
    """

    if seller_scope is not None:
        allowed = set(seller_scope) - internal
        return [branch for branch in branches if branch.salesperson_code in allowed]
    commercial = [branch for branch in branches if branch.salesperson_code not in internal]
    return commercial or list(branches)


# The margin list that leads a NIT with branches of several channels, highest first
# (2026-12-24). A fixed order, not each product's margins: one channel leads the whole
# quotation, so its list and its margin always go together.
CHANNEL_ORDER = ("margin_list", "margin_market", "margin_mass_food", "margin_wholesale")


def leading_branches(
    branches: Sequence[Branch], margins: Mapping[str, str]
) -> tuple[str, list[Branch]]:
    """The margin list of a whole NIT and the active branches (all, if none is) that have it.

    A NIT whose branches are of several channels takes the highest one (2026-12-24, Daniel):
    Food service, Market, Masivo food, Mayoristas. Before, the person had to pick a branch.

    Args:
        branches (Sequence[Branch]): The branches that count, at least one.
        margins (Mapping[str, str]): Margin list by branch id, from the platform's master (it
            knows the seller's team); a branch it does not have goes by channel and center.

    Returns:
        tuple[str, list[Branch]]: The margin list and its branches.
    """

    active = [branch for branch in branches if branch.is_active] or list(branches)
    fields = [
        margins.get(branch.branch_id or "")
        or customer_margin_field(branch.channel, branch.billing_center_code)
        for branch in active
    ]
    highest = min(fields, key=CHANNEL_ORDER.index)
    leading = [branch for branch, name in zip(active, fields, strict=True) if name == highest]
    return highest, leading


def price_lists_of(branches: Sequence[Branch]) -> list[str]:
    """The price lists of the active branches (all, if none is), by code."""

    active = [branch for branch in branches if branch.is_active] or list(branches)
    return sorted({branch.price_list_id for branch in active if branch.price_list_id})


def billing_center(branches: Sequence[Branch]) -> tuple[str | None, bool]:
    """The center a quotation starts from, and whether the branches bill from several.

    If any branch bills from a Coast center, the most frequent Coast center among them wins
    (the higher liquor tax); otherwise the most frequent center.
    """

    centers = [item.billing_center_code for item in branches]
    coast = [code for code in centers if code in pricing.COAST_CENTERS]
    center, _ = _majority(coast) if coast else _majority(centers)
    _, differ = _majority(centers)
    return center, differ


def customer_context(
    nit: str,
    branches: Sequence[Branch],
    price_list_customers: int | None = None,
    leading: Sequence[Branch] | None = None,
) -> CustomerContext:
    """Merge the branches of a customer: the majority among the active ones decides, but a
    Coast billing center among them wins (see :func:`billing_center`).

    The lines are costed from that center, unless the branches bill from several centers
    and the list leaves the warehouses to the centers: such a customer is delivered in
    several regions, so it is costed *Nacional* (the highest cost of every warehouse).

    Args:
        nit (str): The customer's NIT.
        branches (Sequence[Branch]): Every branch the warehouse has for the NIT.
        price_list_customers (int | None): Active customers sharing the chosen price list.
        leading (Sequence[Branch] | None): The branches that give the channel, the list and
            the seller (:func:`leading_branches`); ``None``: every active one. The center,
            and so the cost, always comes from every active branch.

    Returns:
        CustomerContext: Channel, price list, operation center and seller, with warnings.
    """

    active = [item for item in branches if item.is_active] or list(branches)
    leaders = list(leading) if leading else active
    warnings: list[str] = []
    if not any(item.is_active for item in branches):
        warnings.append("cliente_inactivo")
    channel_code, _ = _majority(item.channel_code for item in leaders)
    channel = next((item.channel for item in leaders if item.channel_code == channel_code), None)
    if channel_code is None:
        warnings.append("sin_canal")
    price_list_id, _ = _majority(item.price_list_id for item in leaders)
    if len(price_lists_of(active)) > 1:
        warnings.append("listas_distintas")
    if price_list_id is None:
        warnings.append("sin_lista")
        price_list_id = vocabulary.DEFAULT_PRICE_LIST
    list_name = next(
        (item.price_list_name for item in leaders if item.price_list_id == price_list_id), None
    )
    center, centers_differ = billing_center(active)
    if centers_differ:
        warnings.append("co_distintos")
    seller, _ = _majority(item.salesperson_code for item in leaders)
    seller_name = next(
        (item.salesperson_name for item in leaders if item.salesperson_code == seller), None
    )
    if price_list_customers is not None and price_list_customers > 1:
        warnings.append("lista_compartida")
    name = next((item.legal_name for item in active if item.legal_name), None)
    national = centers_differ and pricing.centers_set_cost(price_list_id)
    return CustomerContext(
        nit=nit,
        name=name,
        channel_code=channel_code,
        channel=channel,
        price_list_id=price_list_id,
        price_list_name=list_name,
        price_list_customers=price_list_customers,
        billing_center_code=center,
        salesperson_code=seller,
        salesperson_name=seller_name,
        warnings=tuple(warnings),
        cost_centers=() if national or center is None else (center,),
    )


def list_context(
    code: str,
    name: str | None,
    branches: Sequence[Branch],
    *,
    nit: str = "",
    customer_name: str | None = None,
) -> CustomerContext:
    """How a list update is priced: the list's branches decide, as a customer's do.

    The majority channel among the active branches gives the target margin, and the billing
    centers give the cost (a Coast center wins; several centers on a list without its own
    warehouses cost it *Nacional*), exactly as :func:`customer_context` merges one customer.
    The list is always ``code``; there is no salesperson. A list with no branches is costed
    *Nacional* with the Lista 1 margin (``lista_sin_clientes``).
    """

    nits = {branch.nit for branch in branches if branch.is_active and branch.nit}
    if not branches:
        return CustomerContext(
            nit=nit,
            name=customer_name or name,
            channel_code=None,
            channel=None,
            price_list_id=code,
            price_list_name=name,
            price_list_customers=0,
            billing_center_code=None,
            salesperson_code=None,
            salesperson_name=None,
            warnings=("lista_sin_clientes",),
        )
    merged = customer_context(nit, branches, len(nits))
    dropped = {"listas_distintas", "sin_lista", "cliente_inactivo"}
    warnings = [item for item in merged.warnings if item not in dropped]
    if not nits:
        warnings.append("lista_sin_clientes")
    return replace(
        merged,
        name=customer_name or name,
        price_list_id=code,
        price_list_name=name,
        salesperson_code=None,
        salesperson_name=None,
        warnings=tuple(warnings),
    )


# ------------------------------------------------------------------ supports


def _candidate(agreement: Agreement, reason: str) -> SupportCandidate:
    return SupportCandidate(agreement.id, agreement.calc_method, agreement.program, reason)


def _applied(
    agreement: Agreement,
    amount: Decimal | None,
    share: Decimal | None,
    required: Decimal | None,
    detail: str,
    authorized: Decimal | None = None,
) -> AppliedSupport:
    """The support as the line carries it. ``authorized`` is a minimum margin the support
    sets other than its own JDH margin (a «Precio mínimo autorizado» as a margin)."""

    conditions = None
    if agreement.min_quantity is not None:
        conditions = f"Cantidad mínima {agreement.min_quantity.normalize():f}"
    return AppliedSupport(
        support_id=agreement.id,
        kind=agreement.kind,
        calc_method=agreement.calc_method,
        program=agreement.program,
        amount=money(amount),
        share_of_cost=ratio(share),
        required_margin_pct=ratio(required),
        detail=detail,
        conditions=conditions,
        needs_review=agreement.status == "pendiente_revision",
        valid_from=agreement.valid_from,
        valid_to=agreement.valid_to,
        authorized_margin_pct=ratio(
            authorized if authorized is not None else agreement.supported_margin_pct
        ),
        guaranteed_margin_pct=(
            ratio(agreement.target_margin_pct)
            if agreement.calc_method == GUARANTEED_METHOD
            else None
        ),
        supplier_min_margin_pct=(
            ratio(agreement.supplier_min_margin_pct)
            if agreement.calc_method == GUARANTEED_METHOD
            else None
        ),
    )


def _fixed_guarantee(agreement: Agreement) -> bool:
    """A % Margen Garantizado with the supplier's minimum margin: it pays a fixed amount and
    its supported price is the line's minimum (2026-11-23)."""

    return (
        agreement.calc_method == GUARANTEED_METHOD and agreement.supplier_min_margin_pct is not None
    )


def _target_floor(
    agreement: Agreement, product_target: Decimal | None, cost: Decimal | None = None
) -> Decimal | None:
    """Minimum margin an exception support authorizes (no money of the supplier).

    A «Precio mínimo autorizado» (2026-12-16) is that price, per inventory unit, as a margin
    over the line's cost: ``1 − cost / price``, so the line's minimum price is the price.
    """

    if agreement.calc_method == "margen_minimo":
        return agreement.min_margin_pct
    if agreement.calc_method == PRICE_FLOOR_METHOD:
        return price_floor_margin(agreement, cost)
    base = agreement.list_margin_pct if agreement.list_margin_pct is not None else product_target
    if base is None or agreement.supplier_value is None:
        return None
    return base - agreement.supplier_value


NO_EFFECT = "Apoyo sin efecto"


def _without_effect(agreement: Agreement, share: Decimal) -> bool:
    """A support with money that brings none today: a $ Costo Apoyado over today's cost, or a
    value of 0 (2026-12-18, as the order validator's «Apoyo sin efecto»). A % Margen Garantizado
    without the supplier's minimum is left out: at 0 it still guarantees its margin."""

    return share <= ZERO and agreement.calc_method != GUARANTEED_METHOD


def _no_floor(agreement: Agreement) -> str:
    """Why an exception sets no minimum on the line."""

    if agreement.calc_method == PRICE_FLOOR_METHOD:
        return "Sin costo o sin precio mínimo autorizado para calcular el mínimo"
    return "Sin margen mínimo autorizado"


def _floor_detail(agreement: Agreement, floor: Decimal) -> str:
    """How an exception sets the line's minimum, as the screen shows it."""

    price = floor_price(agreement)
    if agreement.calc_method == PRICE_FLOOR_METHOD and price is not None:
        return f"Precio mínimo autorizado {price:,.2f} por unidad (margen {pct(floor)})"
    return f"Margen mínimo autorizado {pct(floor)}"


def pick_support(
    agreements: Sequence[Agreement],
    *,
    nit: str,
    sku: str,
    supplier_code: str | None,
    channel: str | None,
    scope: CustomerScope | None,
    cost: Decimal | None,
    product_target: Decimal | None,
    day: date,
) -> tuple[AppliedSupport | None, tuple[SupportCandidate, ...], tuple[str, ...]]:
    """The support a quotation line is priced with.

    Among the supports in force today that cover the customer and the SKU, the one that
    brings the most money per unit of cost wins. A margin exception (``margen_minimo``,
    ``puntos_margen``) brings no money: it only applies when no support with money does,
    and then its authorized minimum is the target. Supports in review or for one
    warehouse are listed as candidates and never applied.

    Returns:
        tuple: The applied support (or ``None``), the candidates not applied and the line
        problems it raises.
    """

    probe = OrderLine(
        row_number=0,
        document="",
        customer_nit=nit,
        sku=sku,
        supplier_code=supplier_code,
        channel=channel,
    )
    money_supports: list[tuple[Decimal, Agreement, str]] = []
    exceptions: list[tuple[Decimal, Agreement]] = []
    candidates: list[SupportCandidate] = []
    problems: list[str] = []
    # The hierarchy (2026-11-24): among the supports that would price the line, the most
    # specific customer level (NIT-sucursal > NIT > group) leaves out the less specific ones.
    top = max(
        (
            agreement_level(agreement)
            for agreement in agreements
            if not agreement.warehouse
            and agreement.status != "pendiente_revision"
            and scope_of(agreement, probe, scope, day) == APPLIES
        ),
        default=GENERAL_LEVEL,
    )
    for agreement in agreements:
        if agreement.warehouse:
            if scope_of(replace(agreement, warehouse=None), probe, scope, day) == APPLIES:
                candidates.append(
                    _candidate(agreement, f"Solo para la bodega {agreement.warehouse}")
                )
                problems.append("apoyo_fuera_bodega")
            continue
        if scope_of(agreement, probe, scope, day) != APPLIES:
            continue
        level = agreement_level(agreement)
        if level not in (GENERAL_LEVEL, top):
            candidates.append(
                _candidate(agreement, f"Hay un apoyo más específico ({LEVEL_LABELS[top]})")
            )
            continue
        if agreement.status == "pendiente_revision":
            candidates.append(_candidate(agreement, "Apoyo en revisión"))
            problems.append("apoyo_en_revision")
            continue
        method = agreement.calc_method
        if method in AMOUNT_METHODS:
            share, how = share_of_cost(agreement, cost, product_target)
            if share is None:
                candidates.append(_candidate(agreement, f"No se puede calcular: {how}"))
            elif _without_effect(agreement, share):
                # It brings no money today (BI, 2026-12-18): listed, never applied, so it
                # does not keep a JDH exception out of the line.
                candidates.append(_candidate(agreement, f"{NO_EFFECT}: {how}"))
                problems.append(vocabulary.NO_EFFECT_SUPPORT)
            else:
                money_supports.append((share, agreement, how))
        elif method in _TARGET_METHODS:
            floor = _target_floor(agreement, product_target, cost)
            if floor is None:
                candidates.append(_candidate(agreement, _no_floor(agreement)))
            else:
                exceptions.append((floor, agreement))
        else:
            candidates.append(_candidate(agreement, "Rebate sobre ventas: se liquida por periodo"))

    if money_supports:
        share, chosen, how = max(
            money_supports, key=lambda item: (item[0], item[1].valid_to or date.max)
        )
        for _, other, _ in money_supports:
            if other.id != chosen.id:
                candidates.append(_candidate(other, "Otro apoyo trae más dinero"))
        amount = None if cost is None else share * cost
        required = _list_target(chosen, product_target)
        applied = _applied(chosen, amount, share, required, f"Apoyo de {how}")
        if chosen.min_quantity is not None:
            problems.append("apoyo_condicionado")
        for _, other in exceptions:
            candidates.append(_candidate(other, "Hay un apoyo con dinero"))
        return applied, tuple(candidates), tuple(dict.fromkeys(problems))
    if exceptions:
        floor, chosen = min(exceptions, key=lambda item: item[0])
        if chosen.calc_method == PRICE_FLOOR_METHOD:
            # The price is the minimum; the optimal stays the list's (2026-12-16).
            applied = _applied(
                chosen, ZERO, ZERO, product_target, _floor_detail(chosen, floor), floor
            )
        else:
            applied = _applied(chosen, ZERO, ZERO, floor, _floor_detail(chosen, floor))
        return applied, tuple(candidates), tuple(dict.fromkeys(problems))
    return None, tuple(candidates), tuple(dict.fromkeys(problems))


def category_exception(
    agreements: Sequence[Agreement],
    *,
    nit: str,
    sku: str,
    supplier_code: str | None,
    channel: str | None,
    category: str | None,
    scope: CustomerScope | None,
    day: date,
) -> CategoryException | None:
    """The customer's margin exception by the product's category in force today (2026-12-16),
    the one that sets the line's minimum margin; ``None`` without one or without a category."""

    if not category:
        return None
    probe = OrderLine(
        row_number=0,
        document="",
        customer_nit=nit,
        sku=sku,
        supplier_code=supplier_code,
        channel=channel,
        category=category,
    )
    found = category_floor(
        [
            agreement
            for agreement in agreements
            if agreement.product_category and scope_of(agreement, probe, scope, day) == APPLIES
        ]
    )
    if found is None or found.min_margin_pct is None:
        return None
    return CategoryException(
        support_id=found.id,
        category=found.product_category or category,
        margin_pct=ratio(found.min_margin_pct),  # type: ignore[arg-type]
        program=found.program,
        valid_to=found.valid_to,
    )


def _covering_nit(
    agreement: Agreement,
    *,
    sku: str,
    supplier_code: str | None,
    scopes: Mapping[str, CustomerScope],
    day: date,
) -> str | None:
    """A customer of the list the agreement covers today (its NIT), or ``None``.

    An agreement for one customer is checked against that customer only; any other is
    checked once per distinct scope (channel, business unit, regional) of the list's
    customers, so a list of thousands of customers costs a handful of checks.
    """

    def covers(nit: str, scope: CustomerScope) -> bool:
        probe = OrderLine(
            row_number=0, document="", customer_nit=nit, sku=sku, supplier_code=supplier_code
        )
        return scope_of(agreement, probe, scope, day) == APPLIES

    if agreement.customer_nit:
        scope = scopes.get(agreement.customer_nit)
        if scope is None:
            return None
        return agreement.customer_nit if covers(agreement.customer_nit, scope) else None
    seen: set[tuple[frozenset[str], frozenset[str], frozenset[str]]] = set()
    for nit, scope in scopes.items():
        profile = (scope.channels, scope.business_units, scope.regionals)
        if profile in seen:
            continue
        seen.add(profile)
        if covers(nit, scope):
            return nit
    return None


def pick_list_support(
    agreements: Sequence[Agreement],
    *,
    sku: str,
    supplier_code: str | None,
    scopes: Mapping[str, CustomerScope],
    cost: Decimal | None,
    product_target: Decimal | None,
    policy: QuotationPolicy,
    family: str,
    day: date,
) -> tuple[
    AppliedSupport | None, tuple[SupportCandidate, ...], tuple[SupportOption, ...], tuple[str, ...]
]:
    """The support a list update's line is priced with, and every support of the list.

    A price list serves all its customers, so every support in force that covers at least
    one of them (``scopes``, by NIT) is listed with the minimum and optimal price it leaves.
    The one with the **lowest minimum price** is applied (then the lowest optimal price, then
    the one that lasts longer). Supports in review, for one warehouse, rebates and those
    whose value cannot be computed are listed with the reason and never applied.

    Returns:
        tuple: The applied support (or ``None``), the ones not applied as candidates, every
        option with its prices, and the line problems they raise.
    """

    options: list[tuple[SupportOption, Agreement, Decimal | None]] = []
    problems: list[str] = []

    def prices(
        amount: Decimal,
        target: Decimal | None,
        authorized: Decimal | None = None,
        method: str | None = None,
        fixed: bool = False,
    ) -> tuple[Decimal | None, Decimal | None]:
        floor = authorized if authorized is not None else minimum_margin(target, policy)
        # A guaranteed margin without the supplier's minimum has no minimum price (the
        # supplier covers any price); with it, the minimum is its supported price.
        open_guarantee = method == GUARANTEED_METHOD and not fixed
        low = None if open_guarantee else minimum_price(cost, amount, floor)
        optimal = supported_price(cost, amount, target, family, method, fixed)
        if optimal is not None and low is not None:
            optimal = max(optimal, low)
        return low, optimal

    for agreement in agreements:
        probe = replace(agreement, warehouse=None) if agreement.warehouse else agreement
        nit = _covering_nit(probe, sku=sku, supplier_code=supplier_code, scopes=scopes, day=day)
        if nit is None:
            continue
        base = SupportOption(
            support_id=agreement.id,
            kind=agreement.kind,
            calc_method=agreement.calc_method,
            program=agreement.program,
            detail="",
            customer_nit=agreement.customer_nit,
            valid_to=agreement.valid_to,
            # A business group's support (no NIT): it covers the group, not the whole list.
            customer_group=None if agreement.customer_nit else agreement.customer_group,
        )
        reason: str | None = None
        if agreement.warehouse:
            reason = f"Solo para la bodega {agreement.warehouse}"
            problems.append("apoyo_fuera_bodega")
        elif agreement.status == "pendiente_revision":
            reason = "Apoyo en revisión"
            problems.append("apoyo_en_revision")
        method = agreement.calc_method
        if method in AMOUNT_METHODS:
            share, how = share_of_cost(agreement, cost, product_target)
            if share is None:
                options.append(
                    (
                        replace(base, detail=how, reason=f"No se puede calcular: {how}"),
                        agreement,
                        None,
                    )
                )
                continue
            if _without_effect(agreement, share):
                # It brings no money today (2026-12-18): listed, never applied.
                options.append(
                    (
                        replace(base, detail=f"Apoyo de {how}", amount=ZERO, reason=NO_EFFECT),
                        agreement,
                        None,
                    )
                )
                problems.append(vocabulary.NO_EFFECT_SUPPORT)
                continue
            amount = money(share * cost) if cost is not None else None
            required = target = _list_target(agreement, product_target)
            fixed = _fixed_guarantee(agreement)
            floor = agreement.supported_margin_pct
            if fixed and floor is None:
                # The supported price: the net cost at the guaranteed margin.
                floor = required = agreement.target_margin_pct
            low, optimal = prices(amount or ZERO, target, floor, method, fixed)
            option = replace(
                base,
                detail=f"Apoyo de {how}",
                amount=amount,
                required_margin_pct=ratio(required),
                min_price=low,
                optimal_price=optimal,
                reason=reason,
            )
            options.append((option, agreement, share))
        elif method in _TARGET_METHODS:
            floor = _target_floor(agreement, product_target, cost)
            if floor is None:
                options.append((replace(base, reason=_no_floor(agreement)), agreement, None))
                continue
            # A minimum price keeps the list's optimal (2026-12-16); a minimum margin is both.
            by_price = method == PRICE_FLOOR_METHOD
            required = product_target if by_price else floor
            low, optimal = prices(ZERO, required, floor if by_price else None)
            option = replace(
                base,
                detail=_floor_detail(agreement, floor),
                amount=ZERO,
                required_margin_pct=ratio(required),
                min_price=low,
                optimal_price=optimal,
                reason=reason,
            )
            options.append((option, agreement, ZERO))
        else:
            options.append(
                (
                    replace(base, reason="Rebate sobre ventas: se liquida por periodo"),
                    agreement,
                    None,
                )
            )

    usable = [item for item in options if item[0].reason is None and item[2] is not None]
    chosen: tuple[SupportOption, Agreement, Decimal | None] | None = None
    if usable:
        chosen = min(
            usable,
            key=lambda item: (
                item[0].min_price is None,
                item[0].min_price or ZERO,
                item[0].optimal_price or ZERO,
                -(item[2] or ZERO),
                -(item[1].valid_to or date.max).toordinal(),
            ),
        )
    applied: AppliedSupport | None = None
    if chosen is not None:
        option, agreement, share = chosen
        authorized = (
            _target_floor(agreement, product_target, cost)
            if agreement.calc_method == PRICE_FLOOR_METHOD
            else None
        )
        applied = _applied(
            agreement, option.amount, share, option.required_margin_pct, option.detail, authorized
        )
        if agreement.min_quantity is not None:
            problems.append("apoyo_condicionado")
    listed = tuple(
        replace(option, applied=chosen is not None and option.support_id == chosen[0].support_id)
        # The applied one first, then the usable ones by minimum price, then the rest.
        for option, _, _ in sorted(
            options,
            key=lambda item: (
                chosen is None or item[0].support_id != chosen[0].support_id,
                item[0].reason is not None,
                item[0].min_price is None,
                item[0].min_price or ZERO,
            ),
        )
    )
    candidates = tuple(
        _candidate(agreement, option.reason or "Otro apoyo deja un precio mínimo más bajo")
        for option, agreement, _ in options
        if chosen is None or option.support_id != chosen[0].support_id
    )
    return applied, candidates, listed, tuple(dict.fromkeys(problems))


# ------------------------------------------------------------------ lines


def _first(*values):
    return next((value for value in values if value is not None), None)


def list_sale_fields(sale: LastSale | None) -> dict[str, Any]:
    """The columns a list update's line takes from its last sale, as :func:`build_line` writes
    them. They only inform: in a list update no price, margin, floor or count depends on
    them, so they can be filled later without touching the rest of the line (2026-11-20)."""

    return {
        "last_gross_price": money(sale.gross_price) if sale else None,
        "last_discount_pct": sale.discount_pct if sale else None,
        "last_sale_date": sale.sale_date if sale else None,
        "last_document": sale.document if sale else None,
        "last_sale_unit": sale.sale_unit if sale else None,
        "last_quantity": sale.quantity if sale else None,
        "sales_in_window": sale.sales_in_window if sale else 0,
        "last_sale_price": money(sale.net_price) if sale else None,
        "last_sale_cost": money(sale.unit_cost) if sale else None,
    }


def build_line(
    position: int,
    sku: str,
    sale: LastSale | None,
    *,
    item: ItemInfo | None = None,
    nit: str,
    channel: str | None,
    scope: CustomerScope | None,
    product: ProductMaster | None,
    supplier_name: str | None,
    margin_field: str | None = None,
    cost: CostInfo | None,
    list_price: ListPrice | None,
    tax: ValueTaxKey | None,
    agreements: Sequence[Agreement],
    policy: QuotationPolicy,
    day: date,
    line_id: UUID,
    price_family: str = pricing.GENERAL,
    regional: str = vocabulary.NATIONAL,
    increase: Decimal | None = None,
    list_scopes: Mapping[str, CustomerScope] | None = None,
    base_price: Decimal | None = None,
    origin: str | None = None,
    latest_increase: Decimal | None = None,
) -> QuotationLine:
    """Price one SKU from its last sale (if any), current cost, target margin and supports.

    A SKU the advisor adds has no last sale: it comes with the warehouse item (``item``) and
    is priced from scratch. Only the liquor tax is carried as a tax (VAT is not shown).
    The cost is the highest of the supplier's quotation, the inventory of the list's
    warehouse and ``increase`` (a price increase SIESA does not have yet), times the list
    family's factor (see :mod:`pricing`).

    A list update passes ``list_scopes`` (its customers' scopes by NIT): the line is compared
    against ``base_price`` (the price in force on the list) instead of the last sale, the last
    sale goes to ``last_sale_price`` / ``last_sale_cost`` (:func:`list_sale_fields`), and every
    support of the list is listed with its prices (see :func:`pick_list_support`).

    A price goes down once, not step by step (2026-12-04): while the inventory cost is more
    than the tolerance over the quotation, an old dearer lot (:func:`pricing.dearer_old_lot`,
    2026-12-09), the optimal price never goes under the current one (``cost_transition``). A
    rise is not held. The minimum price stays the floor of the cost in force.
    ``latest_increase`` (the new cost of the SKU's latest price increase, loaded in SIESA or
    not) is only shown.
    """

    problems: list[str] = []
    if product is None:
        problems.append("producto_no_sincronizado")
    for_list = list_scopes is not None
    source = (item or sale) if for_list else (sale if sale is not None else item)
    is_active = all(value.is_active for value in (source, cost) if value is not None)
    if not is_active:
        problems.append(vocabulary.INACTIVE_ITEM)
    supplier_code = _first(
        product.supplier_code if product else None, source.supplier_code if source else None
    )
    # The customer's business-unit margin list (see ``customer_margin_field``).
    field_name = margin_field or channel_field(channel)
    product_target = margin_for(product.margins, field_name) if product else None
    basis = BASIS.get(field_name, "lista")
    cost_value, cost_source = pricing.effective_cost(
        cost.quote_cost if cost else None,
        cost.inventory_cost if cost else None,
        cost_factor(policy, price_family),
        increase,
    )
    if cost_value is None:
        problems.append("sin_costo")
    if cost is not None and cost.discarded_quote is not None:
        problems.append("cotizacion_descartada")

    options: tuple[SupportOption, ...] = ()
    if list_scopes is not None:
        support, candidates, options, support_problems = pick_list_support(
            agreements,
            sku=sku,
            supplier_code=supplier_code,
            scopes=list_scopes,
            cost=cost_value,
            product_target=product_target,
            policy=policy,
            family=price_family,
            day=day,
        )
    else:
        support, candidates, support_problems = pick_support(
            agreements,
            nit=nit,
            sku=sku,
            supplier_code=supplier_code,
            channel=channel,
            scope=scope,
            cost=cost_value,
            product_target=product_target,
            day=day,
        )
    problems.extend(support_problems)
    target = product_target
    if support is not None and support.required_margin_pct is not None:
        target, basis = support.required_margin_pct, "apoyo"
    if target is None:
        problems.append("sin_margen_objetivo")
    amount = support.amount if support and support.amount is not None else ZERO
    floor = minimum_margin(target, policy)
    if support is not None and support.authorized_margin_pct is not None:
        # JDH authorized going down to this margin with the support (Precio Apoyado Mínimo).
        floor = support.authorized_margin_pct
    elif support is not None and support.guaranteed_margin_pct is not None:
        # The supplier guarantees this margin at any price: it is the line's floor, and the
        # margin with the support never falls under it, so the line passes (BI, 2026-11-18).
        floor = support.guaranteed_margin_pct
    category = source.category if source else None
    by_category = (
        None
        if for_list
        else category_exception(
            agreements,
            nit=nit,
            sku=sku,
            supplier_code=supplier_code,
            channel=channel,
            category=category,
            scope=scope,
            day=day,
        )
    )
    if by_category is not None:
        # The customer's exception by category is the minimum whatever the support (BI,
        # 2026-12-16); the optimal margin stays the support's or, without one, the list's.
        floor = by_category.margin_pct
    # The liquor tax SIESA has in the customer's list; else the margin master's value for
    # the customer's regional (the Coast pays more on some SKUs).
    tax_amount = None
    if tax is not None:
        master_tax = None
        if product is not None:
            master_tax = (
                _first(product.liquor_tax_coast, product.liquor_tax)
                if regional == vocabulary.COAST
                else product.liquor_tax
            )
        tax_amount = _first(list_price.value_tax_amount if list_price else None, master_tax)
    if for_list:
        last_price = money(base_price)
    else:
        last_price = money(sale.net_price) if sale else None
    guaranteed = support is not None and support.open_guarantee
    current_with_support = margin(
        last_price,
        cost_value,
        (support.amount_at(cost_value, last_price) or ZERO) if guaranteed else amount,
    )
    # A guaranteed margin with no supplier minimum has no minimum price: the supplier covers
    # any price down to its margin (BI, 2026-11-18); the line is judged by its margin with the
    # support. With the supplier's minimum (2026-11-23) the minimum price is its supported
    # price: the net cost at the guaranteed margin = the cost at the supplier's minimum.
    min_price = None if guaranteed else minimum_price(cost_value, amount, floor)
    optimal = supported_price(
        cost_value,
        amount,
        target,
        price_family,
        support.calc_method if support else None,
        fixed=support is not None and support.supplier_min_margin_pct is not None,
    )
    if optimal is not None and min_price is not None:
        optimal = max(optimal, min_price)
    # Kept for the popover (inventory · quotation · latest increase); it no longer holds a
    # price (2026-12-09).
    latest = latest_increase if latest_increase is not None else increase
    transition = (
        optimal is not None
        and last_price is not None
        and optimal < last_price
        and pricing.dearer_old_lot(
            cost.inventory_cost if cost else None,
            cost.quote_cost if cost else None,
            policy.cost_convergence,
        )
    )
    if transition:
        optimal = last_price
    return QuotationLine(
        id=line_id,
        position=position,
        sku=sku,
        description=_first(
            product.description if product else None, source.description if source else None
        ),
        # The SIESA unit id (``UNID``) the import file needs; the master copy keeps its name.
        unit=_first(source.unit if source else None, product.unit if product else None),
        pack_factor=pack_units(
            _first(
                product.pack_factor if product else None, source.pack_factor if source else None
            ),
            category,
        ),
        supplier_code=supplier_code,
        supplier_name=supplier_name,
        last_price=last_price,
        last_gross_price=money(sale.gross_price) if sale else None,
        last_discount_pct=sale.discount_pct if sale else None,
        last_sale_date=sale.sale_date if sale else None,
        last_document=sale.document if sale else None,
        last_sale_unit=sale.sale_unit if sale else None,
        last_quantity=sale.quantity if sale else None,
        sales_in_window=sale.sales_in_window if sale else 0,
        list_price=money(list_price.price) if list_price else None,
        vat_pct=_first(product.vat_pct if product else None, source.vat_pct if source else None),
        value_tax_key=tax.key if tax and tax_amount else None,
        value_tax_name=tax.name if tax and tax_amount else None,
        value_tax_amount=money(tax_amount) if tax_amount else None,
        cost=money(cost_value),
        target_margin_pct=ratio(target),
        margin_basis=basis if target is not None else None,
        min_margin_pct=floor,
        current_margin_pct=margin(last_price, cost_value),
        current_margin_with_support_pct=current_with_support,
        min_price=min_price,
        support=support,
        support_candidates=candidates,
        stock_on_hand=cost.stock if cost else None,
        stock_available=cost.available if cost else None,
        problems=tuple(dict.fromkeys(problems)),
        origin=origin or (vocabulary.HISTORY if sale is not None else vocabulary.ADDED),
        last_sale_price=money(sale.net_price) if for_list and sale else None,
        last_sale_cost=money(sale.unit_cost) if for_list and sale else None,
        support_options=options,
        quote_cost=money(cost.quote_cost) if cost and cost.quote_cost is not None else None,
        discarded_quote_cost=money(cost.discarded_quote) if cost else None,
        inventory_cost=money(cost.inventory_cost) if cost else None,
        cost_source=cost_source,
        cost_center=cost.center_code if cost is not None and cost_value is not None else None,
        increase_cost=money(increase) if increase is not None else None,
        latest_increase_cost=money(latest) if latest is not None else None,
        cost_transition=transition,
        optimal_price=optimal,
        # The support is already in the margin: a line it covers is not flagged.
        below_target=(
            is_active
            and current_with_support is not None
            and floor is not None
            and current_with_support < floor
        ),
        is_active=is_active,
        category=category,
        category_exception=by_category,
    )


def local_line(
    position: int,
    sku: str,
    *,
    description: str,
    supplier_name: str | None,
    vat_pct: Decimal,
    new_price: Decimal,
    line_id: UUID,
) -> QuotationLine:
    """A product the advisor quotes that SIESA does not have (``origin: local``).

    It has no last sale, cost, target, support, unit or category: only what the advisor
    wrote and its price before VAT. The rule does not judge it and it is never exported.
    """

    line = QuotationLine(
        id=line_id,
        position=position,
        sku=sku,
        description=description,
        unit=None,
        pack_factor=None,
        supplier_code=None,
        supplier_name=supplier_name,
        last_price=None,
        last_gross_price=None,
        last_discount_pct=None,
        last_sale_date=None,
        last_document=None,
        last_sale_unit=None,
        last_quantity=None,
        sales_in_window=0,
        list_price=None,
        vat_pct=vat_pct,
        value_tax_key=None,
        value_tax_name=None,
        value_tax_amount=None,
        cost=None,
        target_margin_pct=None,
        margin_basis=None,
        min_margin_pct=None,
        current_margin_pct=None,
        current_margin_with_support_pct=None,
        min_price=None,
        problems=(vocabulary.LOCAL_PRODUCT,),
        origin=vocabulary.LOCAL,
    )
    return reprice(line, new_price)


def local_sku(lines: Sequence[QuotationLine]) -> str:
    """The next ``LOC-<n>`` of a quotation: one more than the highest it has used."""

    numbers = [
        int(match.group(1))
        for line in lines
        if line.is_local and (match := _LOCAL_SKU.fullmatch(line.sku))
    ]
    return f"{vocabulary.LOCAL_SKU_PREFIX}{max(numbers, default=0) + 1}"


def is_local_sku(sku: str) -> bool:
    """Whether a SKU has the shape of a local product (``LOC-<n>``), never a SIESA code."""

    return _LOCAL_SKU.fullmatch(sku.strip()) is not None


def reprice(line: QuotationLine, new_price: Decimal | None) -> QuotationLine:
    """The line with the advisor's price (``None`` clears it) and what it implies."""

    if new_price is None:
        return replace(
            line,
            new_price=None,
            new_margin_pct=None,
            new_margin_with_support_pct=None,
            variation_pct=None,
            compliance=None,
        )
    price = money(new_price)
    priced = replace(
        line,
        new_price=price,
        new_margin_pct=margin(price, line.cost),
        # Read at the new price: a % Margen Garantizado's money depends on it.
        new_margin_with_support_pct=margin(
            price, line.cost, replace(line, new_price=price).support_amount
        ),
        variation_pct=variation(price, line.last_price),
    )
    return replace(priced, compliance=compliance(priced))


def price_with_taxes(line: QuotationLine) -> Decimal | None:
    """New price (else last price) plus the liquor tax, for display. VAT is not added."""

    base = _first(line.new_price, line.last_price)
    if base is None:
        return None
    return money(base + (line.value_tax_amount or ZERO))


def exported(lines: Sequence[QuotationLine]) -> list[QuotationLine]:
    """Lines that go to the files: in SIESA, active and with a new price above zero.

    A local product never goes: SIESA does not have it. So it neither counts as changed nor
    blocks the confirmation.
    """

    return [
        line
        for line in lines
        if not line.is_local
        and line.is_active
        and line.new_price is not None
        and line.new_price > 0
    ]


def counts(lines: Sequence[QuotationLine]) -> tuple[int, int, int, int]:
    """Lines, lines that go to the files, of those the ones that break the rule, and lines
    whose last price is under the minimum margin."""

    changed = exported(lines)
    blocked = [line for line in changed if line.compliance != vocabulary.MEETS]
    below = [line for line in lines if line.below_target]
    return len(lines), len(changed), len(blocked), len(below)


__all__ = [
    "build_line",
    "compliance",
    "counts",
    "customer_context",
    "exported",
    "is_local_sku",
    "is_service",
    "local_line",
    "local_sku",
    "margin",
    "minimum_margin",
    "minimum_price",
    "pack_units",
    "pick_support",
    "price_at_margin",
    "price_for_margin",
    "price_with_taxes",
    "reprice",
    "variation",
]
