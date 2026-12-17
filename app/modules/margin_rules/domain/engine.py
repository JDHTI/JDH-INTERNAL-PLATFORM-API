"""The margin of each product: its supplier's, corrected by the exceptions.

For each of Food Service, Mayoristas and Masivo Food the first exception that applies wins:

1. A SKU exception.
2. An exception of the product's supplier: group, then subcategory, then category.
3. A general exception: group, then subcategory, then category.
4. Otherwise, the supplier's margin.

Within each step an exception of that channel beats one for all channels. Market Apartadó
always takes the supplier's margin. A product whose supplier has no margins gets none, even
when an exception would match: BI configures the supplier first.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from app.modules.commercial_masters.domain.margins import normalize
from app.modules.margin_rules.domain.entities import (
    CHANNEL_FIELDS,
    EXCEPTION_RULE_PREFIX,
    MARKET_FIELD,
    PRODUCT_FIELDS,
    SUPPLIER_RULE,
    MarginException,
    ProductKey,
    ResolvedMargins,
    SupplierMargin,
)

_SCOPE_RANK = {"sku": 0, "grupo": 0, "subcategoria": 1, "categoria": 2}


def _key(value: object) -> str:
    return normalize(value)


def _product_values(product: ProductKey) -> dict[str, str]:
    return {
        "sku": _key(product.sku),
        "grupo": _key(product.group),
        "subcategoria": _key(product.subcategory),
        "categoria": _key(product.category),
    }


def _rank(exception: MarginException, channel: str) -> tuple[int, int, int] | None:
    """Sort key of an exception for a channel; ``None`` when it does not cover the channel."""

    if exception.channel is not None and exception.channel != channel:
        return None
    if exception.scope == "sku":
        level = 0
    elif exception.supplier_code:
        level = 1
    else:
        level = 2
    return (level, _SCOPE_RANK[exception.scope], 0 if exception.channel else 1)


class ExceptionIndex:
    """The active exceptions, indexed to find a product's candidates without a full scan."""

    def __init__(self, exceptions: Iterable[MarginException]) -> None:
        self._index: dict[tuple[str, str, str], list[MarginException]] = defaultdict(list)
        for exception in exceptions:
            if not exception.is_active:
                continue
            supplier = _key(exception.supplier_code)
            self._index[(supplier, exception.scope, _key(exception.value))].append(exception)

    def matches(self, product: ProductKey) -> list[MarginException]:
        """The active exceptions that apply to the product, any channel."""

        supplier = _key(product.supplier_code)
        found: list[MarginException] = []
        for scope, value in _product_values(product).items():
            if not value:
                continue
            if supplier:
                found.extend(self._index.get((supplier, scope, value), ()))
            if scope != "sku":
                found.extend(self._index.get(("", scope, value), ()))
        return found


def resolve(
    product: ProductKey,
    supplier: SupplierMargin | None,
    exceptions: Sequence[MarginException],
) -> ResolvedMargins:
    """The product's margins by column, and the rule behind each.

    Args:
        product (ProductKey): The product.
        supplier (SupplierMargin | None): Its supplier's margins, ``None`` when not set.
        exceptions (Sequence[MarginException]): The exceptions that match the product
            (:meth:`ExceptionIndex.matches`).

    Returns:
        ResolvedMargins: Values and rules keyed by product margin column.
    """

    if supplier is None or not supplier.is_configured:
        return ResolvedMargins(dict.fromkeys(PRODUCT_FIELDS), dict.fromkeys(PRODUCT_FIELDS))
    base = supplier.by_field()
    values = dict(base)
    rules = {name: (SUPPLIER_RULE if base[name] is not None else None) for name in PRODUCT_FIELDS}
    for channel, field_name in CHANNEL_FIELDS.items():
        ranked = [
            (rank, exception)
            for exception in exceptions
            if exception.is_active and (rank := _rank(exception, channel)) is not None
        ]
        if not ranked:
            continue
        _, winner = min(ranked, key=lambda item: item[0])
        values[field_name] = winner.margin
        rules[field_name] = f"{EXCEPTION_RULE_PREFIX}{winner.id}"
    values[MARKET_FIELD] = base[MARKET_FIELD]
    return ResolvedMargins(values, rules)
