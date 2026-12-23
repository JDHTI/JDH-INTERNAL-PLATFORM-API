"""The purchases views: age buckets, groups with their lead times, lines and months."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import DependencyUnavailableError, InvalidInputError
from app.modules.purchases.application.service import PurchasesService
from app.modules.purchases.domain.entities import bucket_of
from tests.modules.purchases.fakes import TODAY, FakeLeadTimes, FakePurchaseSource


def _service(source=None, lead_times=None) -> PurchasesService:
    return PurchasesService(
        source or FakePurchaseSource(), lead_times or FakeLeadTimes(), today=lambda: TODAY
    )


def test_the_age_buckets() -> None:
    assert [bucket_of(days) for days in (0, 15, 16, 30, 31, 60, 61, 868)] == [
        "0-15",
        "0-15",
        "16-30",
        "16-30",
        "31-60",
        "31-60",
        "61+",
        "61+",
    ]


def test_the_filters_write_the_co_and_the_nit_as_the_warehouse() -> None:
    filters = _service().filters(co="1", nit="890900161-6", supplier=" 233 ", search="  ")

    assert (filters.co, filters.nit, filters.supplier, filters.search) == (
        "001",
        "890900161",
        "233",
        None,
    )


def test_pending_by_supplier_with_buckets_and_lead_times() -> None:
    service = _service()

    summary = asyncio.run(service.pending(service.filters(), "proveedor"))

    assert [(b.label, b.value, b.lines) for b in summary.buckets] == [
        ("0-15", Decimal(1600), 2),
        ("16-30", Decimal(0), 0),
        ("31-60", Decimal(400), 1),
        ("61+", Decimal(10), 1),
    ]
    assert summary.buckets[0].share == Decimal(1600) / Decimal(2010)
    team, familia = summary.rows  # the largest pending value first
    assert (team.key, team.name, team.value, team.orders, team.lines) == (
        "8",
        "TEAM FOODS",
        Decimal(1010),
        2,
        2,
    )
    assert team.oldest_order_date == date(2024, 7, 22) and team.oldest_days == 868
    assert team.old_value == Decimal(10)
    # Agreed: ODC-2 in 003 has 2 days; OCI-43 in 001 with Team's NIT has none.
    assert team.agreed_lead_days == Decimal(2)
    assert team.real_lead_days == Decimal(2)
    assert familia.agreed_lead_days == Decimal(8) and familia.real_lead_days == Decimal(5)
    total = summary.total
    assert (total.key, total.name, total.value, total.orders, total.lines) == (
        None,
        "Total",
        Decimal(2010),
        3,
        4,
    )
    # Weighted by pending value: (8 × 1000 + 2 × 1000) / 2000.
    assert total.agreed_lead_days == Decimal(5)
    assert total.real_lead_days == Decimal(4)


def test_pending_by_co_takes_the_names() -> None:
    service = _service()

    summary = asyncio.run(service.pending(service.filters(), "co"))

    assert [(row.key, row.name) for row in summary.rows] == [
        ("001", "ANTIOQUIA"),
        ("003", "CENTRO"),
    ]


def test_by_order_there_is_no_real_lead_time() -> None:
    service = _service()

    summary = asyncio.run(service.pending(service.filters(), "orden"))

    assert {row.key for row in summary.rows} == {"ODC-1", "ODC-2", "OCI-43"}
    assert all(row.real_lead_days is None for row in summary.rows)


def test_the_filters_and_the_search_narrow_the_lines() -> None:
    service = _service()

    by_co = asyncio.run(service.pending(service.filters(co="003"), "proveedor"))
    by_text = asyncio.run(service.pending(service.filters(search="oci-43"), "proveedor"))
    by_nit = asyncio.run(service.pending(service.filters(nit="890900161"), "proveedor"))

    assert by_co.total.lines == 1 and by_co.total.real_lead_days == Decimal(2)
    assert by_text.total.lines == 1 and by_text.total.value == Decimal(10)
    assert by_nit.total.lines == 2 and by_nit.total.real_lead_days == Decimal(5)


def test_a_row_of_a_warehouse_or_an_order_opens_exactly_its_lines() -> None:
    service = _service()

    by_warehouse = asyncio.run(service.pending_lines(service.filters(warehouse="BTA1")))
    by_order = asyncio.run(service.pending_lines(service.filters(document="ODC-1")))
    summary = asyncio.run(service.pending(service.filters(warehouse="BTA1"), "proveedor"))

    assert [item.document for item in by_warehouse.items] == ["ODC-2"]
    assert {item.document for item in by_order.items} == {"ODC-1"} and by_order.total == 2
    assert summary.total.real_lead_days == Decimal(2)  # only BTA1's entries


def test_without_agreed_days_there_is_no_agreed_lead_time() -> None:
    service = _service(lead_times=FakeLeadTimes({}))

    summary = asyncio.run(service.pending(service.filters(), "proveedor"))

    assert summary.total.agreed_lead_days is None


def test_the_lines_by_bucket_sorted_and_paged() -> None:
    service = _service()

    old = asyncio.run(service.pending_lines(service.filters(), bucket="61+"))
    by_days = asyncio.run(service.pending_lines(service.filters(), sort="days", size=2))
    second = asyncio.run(service.pending_lines(service.filters(), sort="days", size=2, page=2))

    assert [item.document for item in old.items] == ["OCI-43"] and old.total == 1
    assert [item.days for item in by_days.items] == [868, 40] and by_days.total == 4
    assert [item.days for item in second.items] == [5, 3]


@pytest.mark.parametrize(
    "kwargs", [{"bucket": "90+"}, {"sort": "price"}, {"page": 0}, {"size": 201}]
)
def test_wrong_line_requests_are_refused(kwargs) -> None:
    service = _service()

    with pytest.raises(InvalidInputError):
        asyncio.run(service.pending_lines(service.filters(), **kwargs))


def test_an_unknown_breakdown_is_refused() -> None:
    service = _service()

    with pytest.raises(InvalidInputError):
        asyncio.run(service.pending(service.filters(), "mes"))
    with pytest.raises(InvalidInputError):
        asyncio.run(service.received(service.filters(), TODAY, TODAY, "orden"))


def test_the_months_default_to_this_year_up_to_today() -> None:
    service = _service()

    assert service.months(None, None) == (date(2026, 1, 1), TODAY)
    assert service.months("2025-02", "2025-02") == (date(2025, 2, 1), date(2025, 2, 28))
    assert service.months("2024-12", "2026-11")[1] == date(2026, 11, 30)
    # The shared date range picker sends days: a single day or any range of them.
    assert service.months("2026-11-03", "2026-11-03") == (date(2026, 11, 3), date(2026, 11, 3))
    assert service.months("2026-10-15", "2026-11-20") == (date(2026, 10, 15), date(2026, 11, 20))
    assert service.months(str(TODAY), None) == (TODAY, TODAY)
    assert service.months("2026-11-01", "2027-01-31")[1] == TODAY


@pytest.mark.parametrize(
    ("since", "until"),
    [
        ("2026-13", None),
        ("enero", None),
        ("2026-05", "2026-04"),
        ("2024-11", "2026-11"),
        ("2026-02-30", None),
        ("2026-11-20", "2026-11-19"),
        ("2024-11-30", "2026-11-01"),
        ("2027-01-01", "2027-01-31"),
    ],
)
def test_wrong_months_are_refused(since, until) -> None:
    with pytest.raises(InvalidInputError):
        _service().months(since, until)


def test_received_months_in_order_and_the_rest_by_net() -> None:
    service = _service()

    months = asyncio.run(service.received(service.filters(), date(2026, 1, 1), TODAY, "mes"))
    suppliers = asyncio.run(
        service.received(service.filters(), date(2026, 1, 1), TODAY, "proveedor")
    )
    centers = asyncio.run(service.received(service.filters(), date(2026, 1, 1), TODAY, "co"))

    assert [row.key for row in months.rows] == ["2026-01", "2026-02"]
    assert months.data_until == date(2026, 12, 5) and months.total.net == Decimal(30)
    assert [row.key for row in suppliers.rows] == ["233", "8", None]
    assert [(row.key, row.name) for row in centers.rows] == [
        ("001", "ANTIOQUIA"),
        ("003", "CENTRO"),
    ]


def test_received_by_origin_in_its_order_and_by_reason_by_value() -> None:
    service = _service()
    year = (date(2026, 1, 1), TODAY)

    origins = asyncio.run(service.received(service.filters(), *year, "origen"))
    reasons = asyncio.run(service.received(service.filters(), *year, "motivo"))

    assert [row.key for row in origins.rows] == [
        "nacional",
        "importacion",
        "gastos_importacion",
    ]
    # The import's costs have no net but go by their value; the rows without a reason last.
    assert [row.key for row in reasons.rows] == [
        "GASTOS DE IMPORTACION 5%",
        "ENTRADAS POR IMPORTACIONES",
        None,
    ]


def test_an_origin_and_a_reason_narrow_the_received() -> None:
    filters = _service().filters(origin=" importacion ", reason="  ")

    assert (filters.origin, filters.reason) == ("importacion", None)
    with pytest.raises(InvalidInputError):
        _service().filters(origin="exterior")


class SlowSource(FakePurchaseSource):
    """Each read waits ``seconds``; it counts how many run at once."""

    def __init__(self, seconds: float) -> None:
        super().__init__()
        self.seconds = seconds
        self.running = self.most = 0

    async def _wait(self) -> None:
        self.running += 1
        self.most = max(self.most, self.running)
        await asyncio.sleep(self.seconds)
        self.running -= 1

    async def entries(self, filters, since, until, by):
        await self._wait()
        return await super().entries(filters, since, until, by)

    async def labels(self, by):
        await self._wait()
        return await super().labels(by)

    async def entries_until(self):
        await self._wait()
        return await super().entries_until()


def test_received_reads_together() -> None:
    source = SlowSource(0.05)
    service = _service(source)

    asyncio.run(service.received(service.filters(), date(2026, 1, 1), TODAY, "co"))

    assert source.most == 3


def test_received_gives_up_before_the_proxy_cuts() -> None:
    service = PurchasesService(SlowSource(1.0), FakeLeadTimes(), today=lambda: TODAY, deadline=0.05)

    with pytest.raises(DependencyUnavailableError, match="intenta de nuevo"):
        asyncio.run(service.received(service.filters(), date(2026, 1, 1), TODAY, "proveedor"))


class SlowPending(FakePurchaseSource):
    """The pending lines and the recent entries each wait ``seconds``."""

    def __init__(self, seconds: float) -> None:
        super().__init__()
        self.seconds = seconds

    async def pending_lines(self):
        await asyncio.sleep(self.seconds)
        return await super().pending_lines()

    async def recent_leads(self, since, until):
        await asyncio.sleep(self.seconds)
        return await super().recent_leads(since, until)


def test_pending_reads_together_under_one_deadline() -> None:
    together = PurchasesService(
        SlowPending(0.2), FakeLeadTimes(), today=lambda: TODAY, deadline=0.35
    )
    slow = PurchasesService(SlowPending(1.0), FakeLeadTimes(), today=lambda: TODAY, deadline=0.05)

    # One after another they would take 0.4 s, past the deadline; together they take 0.2 s.
    assert asyncio.run(together.pending(together.filters(), "proveedor")).total.lines == 4
    with pytest.raises(DependencyUnavailableError, match="intenta de nuevo"):
        asyncio.run(slow.pending(slow.filters(), "proveedor"))


def test_the_year_and_month_narrow_the_pending_orders_by_their_day() -> None:
    service = _service()

    this_year = asyncio.run(service.pending(service.filters(year=2026), "orden"))
    november = asyncio.run(service.pending(service.filters(year=2026, month=11), "orden"))
    everything = asyncio.run(service.pending(service.filters(), "orden"))

    # OCI-43 was placed 868 days ago, in 2024; ODC-1's 40-day line in October.
    assert {row.key for row in everything.rows} == {"ODC-1", "ODC-2", "OCI-43"}
    assert {row.key for row in this_year.rows} == {"ODC-1", "ODC-2"}
    assert this_year.total.lines == 3
    assert november.total.lines == 0


def test_the_year_and_month_win_over_the_days_of_the_entries() -> None:
    service = _service()

    assert service.months("2026-02-01", "2026-02-10", year=2025) == (
        date(2025, 1, 1),
        date(2025, 12, 31),
    )
    assert service.months(None, None, year=2026, month=11) == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    # This month ends today; a month alone is this year's.
    assert service.months(None, None, month=12) == (date(2026, 12, 1), TODAY)


@pytest.mark.parametrize(("year", "month"), [(2027, None), (1999, None), (2026, 13), (2026, 0)])
def test_wrong_years_and_months_are_refused(year, month) -> None:
    with pytest.raises(InvalidInputError):
        _service().months(None, None, year=year, month=month)
    with pytest.raises(InvalidInputError):
        _service().filters(year=year, month=month)
