"""«Cambios de precio» of the products master: the increase history without costs (2026-12-15).

Comercial's directors and coordinators no longer see the increase costs. This view reads the
same stored rows as the history and tells, of each one, only what Comercial sells with:

- **Variation:** the row's change as a fraction (:func:`row_change`), never the costs it comes
  from.
- **Status:** the row's own (``subio``, ``bajo``, ``estable``), else the sign of its change, as
  the increase notice reads it.
- **Optimal prices:** the row's new cost (with the healthy-food tax when it has it, like the
  notice of Costos) at the product's margin of each channel, raised by the quoter's increment
  of its list family, up to the whole peso (:func:`suggested_price`):

  - Food Service: ``margin_list`` and the General increment;
  - Masivo Food: ``margin_mass_food`` and the General increment;
  - Mayoristas: ``margin_wholesale`` and the Wholesale increment.

  Empty when the row has no new cost or the product no margin for the channel.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.commercial_masters.domain.increase_notice import row_change
from app.modules.commercial_masters.domain.price_increases import (
    DOWN,
    FLAT,
    STATUS_LABELS,
    STATUSES,
    UP,
    MonthOption,
    PriceIncrease,
    PriceIncreaseValues,
    SupplierOption,
    suggested_price,
)


@dataclass(frozen=True)
class ChannelMargins:
    """A product's margins of the three channels (fractions: 0.20 is 20 %)."""

    food_service: Decimal | None = None
    wholesale: Decimal | None = None
    mass_food: Decimal | None = None


@dataclass(frozen=True)
class Increments:
    """The quoter's raise on the cost by list family (module ``ajuste-costos``)."""

    general: Decimal = Decimal(0)
    wholesale: Decimal = Decimal(0)


@dataclass(frozen=True)
class OptimalPrices:
    """The suggested price of each channel, in whole pesos; ``None`` when it cannot be told."""

    food_service: Decimal | None = None
    mayoristas: Decimal | None = None
    masivo_food: Decimal | None = None


@dataclass(frozen=True)
class PriceChange:
    """One row of the history as Comercial sees it: no cost at all."""

    id: UUID
    sku: str
    description: str | None
    supplier_code: str | None
    supplier_name: str | None
    category: str | None
    unit: str | None
    regional: str | None
    increased_on: date | None
    notified_on: date | None
    variation_pct: Decimal | None
    status: str | None
    is_pending: bool
    optimal_prices: OptimalPrices

    @property
    def status_label(self) -> str | None:
        """«Subió», «Bajó» or «Estable»."""

        return STATUS_LABELS.get(self.status or "")


@dataclass(frozen=True)
class PriceChangePage:
    items: tuple[PriceChange, ...]
    total: int
    page: int
    size: int
    # Rows by status, and how many are pending, for the whole filter (not the page).
    counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PriceChangeOptions:
    """What the dropdowns offer, each under the other filters but its own."""

    suppliers: tuple[SupplierOption, ...]
    categories: tuple[str, ...]
    # The latest month first; only from the year 2000.
    months: tuple[MonthOption, ...]


def change_status(values: PriceIncreaseValues) -> str | None:
    """The row's status, else the sign of its change; ``None`` when neither is known.

    Args:
        values (PriceIncreaseValues): The stored row.

    Returns:
        str | None: ``subio``, ``bajo``, ``estable`` or ``None``.
    """

    if values.status in STATUSES:
        return values.status
    change = row_change(values)
    if change is None:
        return None
    return UP if change > 0 else DOWN if change < 0 else FLAT


def new_cost(values: PriceIncreaseValues) -> Decimal | None:
    """The cost the optimal prices start from: with the healthy-food tax when the row has it,
    as Costos prices its notice; ``None`` when it is missing or not positive."""

    cost = values.new_cost_with_tax or values.new_cost
    return cost if cost is not None and cost > 0 else None


def optimal_prices(
    values: PriceIncreaseValues, margins: ChannelMargins | None, increments: Increments
) -> OptimalPrices:
    """The suggested price of each channel for a row of the history.

    Args:
        values (PriceIncreaseValues): The stored row.
        margins (ChannelMargins | None): The product's margins; ``None`` when the master does
            not have it.
        increments (Increments): The quoter's increments in force.

    Returns:
        OptimalPrices: Each channel's price up to the whole peso, or ``None``.
    """

    cost = new_cost(values)
    if cost is None or margins is None:
        return OptimalPrices()
    return OptimalPrices(
        food_service=suggested_price(
            cost, margins.food_service, increments.general, whole_pesos=True
        ),
        mayoristas=suggested_price(cost, margins.wholesale, increments.wholesale, whole_pesos=True),
        masivo_food=suggested_price(cost, margins.mass_food, increments.general, whole_pesos=True),
    )


def price_change(
    increase: PriceIncrease, margins: ChannelMargins | None, increments: Increments
) -> PriceChange:
    """A stored row of the history without its costs.

    Args:
        increase (PriceIncrease): The row with its product's data.
        margins (ChannelMargins | None): The product's margins.
        increments (Increments): The quoter's increments in force.

    Returns:
        PriceChange: What «Cambios de precio» shows of it.
    """

    values = increase.values
    return PriceChange(
        id=increase.id,
        sku=values.sku,
        description=increase.description,
        supplier_code=increase.supplier_code,
        supplier_name=increase.supplier_name,
        category=increase.category,
        unit=increase.inventory_unit,
        regional=values.regional,
        increased_on=values.increased_on,
        notified_on=values.notified_on,
        variation_pct=row_change(values),
        status=change_status(values),
        is_pending=increase.is_pending,
        optimal_prices=optimal_prices(values, margins, increments),
    )


__all__ = [
    "ChannelMargins",
    "Increments",
    "OptimalPrices",
    "PriceChange",
    "PriceChangeOptions",
    "PriceChangePage",
    "change_status",
    "new_cost",
    "optimal_prices",
    "price_change",
]
