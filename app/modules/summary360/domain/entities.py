"""Resumen 360: the rules (phase 1, 2026-12-24, agreed with the user and checked by dwh-agent).

- **Period:** a whole year or one month of it (the screen's lists); the current one ends today.
- **Stock:** ``consumo.inventario_corte`` at the last cut of the period's last month (the open
  month carries today's cut). **Sellable** leaves out the promotional warehouses and the
  warehouses of damages and the like: supplier returns, obsolete and short-dated goods, inventory
  differences, non-conforming and expired goods (by the warehouse's description).
- **Days of inventory** = sellable stock ÷ (cost of sales of the period ÷ calendar days of it).
- **Committed capital** = stock + the pending purchase orders (before VAT, today's photo).
- **Payables to suppliers:** accounts 2205 (national) and 2210 (foreign suppliers) of
  ``consumo.cuentas_por_pagar`` at the end of the period (today in the current month), with VAT
  as the books keep them; the leasing with banks (2120) and the advances are not counted. They
  are national: no filter applies. **Days of payment** = payables ÷ (purchases with VAT of the
  period ÷ its days).
- **Net capital** = sellable stock − payables. It mixes stock before VAT with debt with VAT, and
  it is only given nationally without product, channel or C.O. filters.
- **Sales, cost and gross margin:** the copy of Ventas y márgenes (net sale, without the
  commercial discounts). The channel narrows only the sales.
- **Purchases received:** the rule of Compras ingresadas (national plus imported goods).
- **To define:** the recomposed margin (tactical supports and supplier notes cannot be told apart
  yet), the logistic expense (with or without OPL, spread by stock and sales or by volume), the
  margin after logistics and both GMROI (they need the above and the shrinkage).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)

# Warehouses whose stock is not for sale, by their description (2026-12-24).
UNSELLABLE_PATTERN = (
    r"(AVERIA|DEVOLUCION(ES)? (A )?PROVEEDOR|OBSOLETO|CORTA FECHA|DIFERENCIAS DE INVENTARIO"
    r"|NO CONFORME|VENCID)"
)
# The ledger accounts of the payables to suppliers: national and foreign.
PAYABLE_ACCOUNTS = ("2205", "2210")


@dataclass(frozen=True)
class ToDefine:
    """A figure of the mock-up that waits for a rule."""

    key: str
    label: str
    reason: str


TO_DEFINE = (
    ToDefine(
        "recomposed_margin",
        "Margen recompuesto (apoyos tácticos y notas de proveedor)",
        "Las notas de proveedor están juntas en las cuentas 613597, 613598 y 613599 ($17.022 M "
        "en 2026), por tercero y mes de contabilización: falta la regla para separar apoyos "
        "tácticos de notas y llevarlas al mes de la venta.",
    ),
    ToDefine(
        "logistics_expense",
        "Gasto logístico y margen después de logística",
        "El gasto está en las cuentas 52 por C.O. (distribución, bajo techo y abastecimiento). "
        "Falta decidir si va con o sin OPL (ene-nov 2026: $29.772 M sin OPL, $32.345 M con OPL) "
        "y la base del reparto (inventario y venta a costo, o volumen).",
    ),
    ToDefine(
        "gmroi",
        "GMROI y GMROI de la compañía",
        "Dependen del margen recompuesto, del gasto logístico y de las mermas, que no están en el "
        "DWH (candidatos: movimientos de inventario 602, 603 y 611).",
    ),
)


@dataclass(frozen=True)
class SummaryFilters:
    """What the page narrows by. ``co`` and the product values narrow the stock, the sales, the
    purchases and the pending orders; ``channel`` only the sales."""

    since: date
    until: date
    year: int
    month: int | None = None
    co: str | None = None
    category: str | None = None
    subcategory: str | None = None
    line: str | None = None
    manufacturer: str | None = None
    supplier: str | None = None
    channel: str | None = None

    @property
    def national(self) -> bool:
        """No C.O., product or channel filter: the company as a whole."""

        return not any(
            (
                self.co,
                self.category,
                self.subcategory,
                self.line,
                self.manufacturer,
                self.supplier,
                self.channel,
            )
        )


@dataclass(frozen=True)
class StockClose:
    """The stock at one cut: the last of a month (today's in the open month)."""

    month: date
    cutoff: date
    total: Decimal
    sellable: Decimal


@dataclass(frozen=True)
class Payables:
    """What is owed to suppliers at a day, with VAT."""

    cutoff: date
    value: Decimal


@dataclass(frozen=True)
class SalesFigures:
    sales: Decimal = ZERO
    cost: Decimal = ZERO

    @property
    def margin(self) -> Decimal:
        return self.sales - self.cost

    @property
    def margin_pct(self) -> Decimal | None:
        return self.margin / self.sales if self.sales else None


@dataclass(frozen=True)
class MonthPoint:
    """A month of the chart: the stock at its last cut and the cost of its sales."""

    month: date
    closing_stock: Decimal | None
    cost_of_sales: Decimal


@dataclass(frozen=True)
class Summary360:
    filters: SummaryFilters
    days: int
    stock: StockClose | None
    inventory_days: Decimal | None
    pending_value: Decimal
    pending_lines: int
    pending_old_value: Decimal
    pending_read_at: object
    payables: Payables | None
    payment_days: Decimal | None
    purchases_net: Decimal
    purchases_imports: Decimal
    sales: SalesFigures
    month: date
    month_sales: SalesFigures
    monthly: list[MonthPoint] = field(default_factory=list)

    @property
    def committed_capital(self) -> Decimal:
        return (self.stock.total if self.stock else ZERO) + self.pending_value

    @property
    def net_capital(self) -> Decimal | None:
        """Sellable stock minus the payables; nationally only."""

        if not self.filters.national or self.stock is None or self.payables is None:
            return None
        return self.stock.sellable - self.payables.value


def days_of(value: Decimal, per_period: Decimal, days: int) -> Decimal | None:
    """How many days of ``per_period`` (spread over ``days``) ``value`` is; ``None`` without it."""

    if per_period <= ZERO or days <= 0:
        return None
    return value * days / per_period
