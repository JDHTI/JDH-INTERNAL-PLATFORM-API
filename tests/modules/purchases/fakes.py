"""Test doubles of the purchases views."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

from app.modules.purchases.domain.entities import (
    EntryGroup,
    EntryLead,
    PendingLine,
    Product,
    PurchaseFilters,
)

TODAY = date(2026, 12, 7)
READ_AT = datetime(2026, 12, 7, 17, 13, tzinfo=UTC)

FAMILIA = Product("8160", "Toalla Mano", "233", "FAMILIA SANCELA", "ASEO", None, "PAPEL", "FAM")
TEAM = Product("10360", "Aceite Multi Fry", "8", "TEAM FOODS", "ALIMENTOS", None, "DESPENSA", "TF")


def line(
    document: str,
    product: Product,
    value: str,
    days: int,
    *,
    co: str = "001",
    nit: str = "890900161",
    warehouse: str = "MDE1",
) -> PendingLine:
    return PendingLine(
        document=document,
        status="Aprobada",
        co=co,
        warehouse=warehouse,
        product=product,
        nit=nit,
        nit_name="PRODUCTOS FAMILIA S.A." if nit == "890900161" else "TEAM FOODS COLOMBIA S.A.",
        order_date=date.fromordinal(TODAY.toordinal() - days),
        days=days,
        qty_ordered=Decimal(10),
        qty_received=Decimal(0),
        qty_pending=Decimal(10),
        value=Decimal(value),
        value_with_tax=Decimal(value) * Decimal("1.19"),
    )


def entry(total: str, key: str | None = None, name: str | None = None) -> EntryGroup:
    return EntryGroup(
        key=key,
        name=name or key,
        entries=Decimal(total),
        returns=Decimal(0),
        net=Decimal(total),
        documents=1,
        orders=1,
        references=1,
        suppliers=1,
        real_lead_days=Decimal(5),
    )


class FakePurchaseSource:
    """Fixed answers that remember what they were asked."""

    def __init__(self) -> None:
        self.lines = [
            line("ODC-1", FAMILIA, "600", 5),
            line("ODC-1", FAMILIA, "400", 40),
            line("ODC-2", TEAM, "1000", 3, nit="860000006", co="003", warehouse="BTA1"),
            line("OCI-43", TEAM, "10", 868, nit="860000006"),
        ]
        self.leads = [
            EntryLead("001", "MDE1", "ODC-9", FAMILIA, "890900161", 4),
            EntryLead("001", "MDE1", "ODC-8", FAMILIA, "890900161", 6),
            EntryLead("003", "BTA1", "ODC-7", TEAM, "860000006", 2),
        ]
        self.asked: list[tuple] = []

    async def pending_lines(self):
        return list(self.lines), READ_AT

    async def recent_leads(self, since: date, until: date):
        self.asked.append(("leads", since, until))
        return list(self.leads)

    async def entries(self, filters: PurchaseFilters, since: date, until: date, by: str):
        self.asked.append(("groups", filters, since, until, by))
        total = entry("30", None, "Total")
        if by == "mes":
            return [entry("20", "2026-02"), entry("10", "2026-01")], total
        if by == "co":
            return [entry("5", "003"), entry("30", "001")], total
        if by == "origen":
            costs = replace(entry("0", "gastos_importacion"), import_costs=Decimal(7))
            return [costs, entry("2", "importacion"), entry("28", "nacional")], total
        if by == "motivo":
            costs = replace(entry("0", "GASTOS DE IMPORTACION 5%"), import_costs=Decimal(40))
            return [entry("2", "ENTRADAS POR IMPORTACIONES"), costs, entry("28", None)], total
        rows = [entry("5", None), entry("10", "8", "TEAM FOODS"), entry("15", "233", "FAMILIA")]
        return rows, total

    async def entries_until(self) -> date | None:
        return date(2026, 12, 5)

    async def labels(self, by: str):
        return {"co": {"001": "ANTIOQUIA", "003": "CENTRO"}}.get(by, {})


class FakeLeadTimes:
    def __init__(self, days: dict[tuple[str, str], int] | None = None) -> None:
        self.days = days if days is not None else {("001", "890900161"): 8, ("003", "860000006"): 2}

    async def agreed(self):
        return self.days
