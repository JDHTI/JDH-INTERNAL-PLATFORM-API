"""The job of Nivel de servicio de proveedores without a database: what it reads and how it fills
each line's entries and original order."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from app.modules.supplier_service_level.application.access import SupplierServiceLevelAccess
from app.modules.supplier_service_level.application.service import SupplierServiceLevelService
from app.modules.supplier_service_level.domain.entities import (
    REFERENCE_FOUND,
    REFERENCE_NONE,
    REFERENCE_REVIEW,
)
from app.modules.supplier_service_level.domain.ports import StoreResult
from tests.modules.supplier_service_level.fakes import (
    NOW,
    TODAY,
    FakePolicy,
    FakeSource,
    entry,
    header,
    line,
)


class MemoryRepository:
    """The headers, the stored lines and the copied months, in memory."""

    def __init__(self) -> None:
        self.headers: dict[tuple[str, str], object] = {}
        self.lines: dict[str, object] = {}
        self.months: set[date] = set()
        self.shortage_runs: list[tuple[str, str]] = []

    async def store_orders(self, orders, now, keep_existing=False):
        for order in orders:
            key = (order.co, order.document)
            if keep_existing and key in self.headers:
                continue
            self.headers[key] = order
        return len(orders)

    async def orders_by_document(self, documents):
        found = defaultdict(list)
        for (_, document), order in self.headers.items():
            if document in documents:
                found[document].append(order)
        return dict(found)

    async def store_lines(self, since, until, lines, now):
        for item in lines:
            self.lines[item.line_key] = item
        return StoreResult(len(lines), 0, 0)

    async def loaded_months(self):
        return set(self.months)

    async def mark_month(self, period, lines, now):
        self.months.add(period)

    async def refresh_automatic_shortage(self, code, actor, now):
        self.shortage_runs.append((code, actor))
        given = sum(
            1 for item in self.lines.values() if item.qty_received > 0 and item.qty_pending > 0
        )
        return given, 0


def _service(source: FakeSource, repository: MemoryRepository) -> SupplierServiceLevelService:
    return SupplierServiceLevelService(
        repository,  # type: ignore[arg-type]
        source,
        SupplierServiceLevelAccess(FakePolicy(), FakePolicy()),
        sync_days=45,
        orders_days=200,
        start_date=date(2026, 9, 1),
        max_range_days=370,
        backfill_months=1,
        today=lambda: TODAY,
        clock=lambda: NOW,
    )


async def test_the_job_fills_entries_and_original_orders() -> None:
    first = line("a1", document="ODC-35000", ordered_on=date(2026, 11, 3), received="6")
    rest = line("b1", document="ODC-35123", ordered_on=date(2026, 11, 13), reference="00035000")
    typo = line("c1", document="ODC-35200", ordered_on=date(2026, 11, 14), reference="9")
    plain = line("d1", document="ODC-35300", reference="FE190")
    source = FakeSource(
        lines=[first, rest, typo, plain],
        headers=[header("ODC-35000", ordered_on=date(2026, 11, 3))],
        entries=[
            entry(first, date(2026, 11, 7), date(2026, 11, 20)),
            entry(rest, date(2026, 11, 28)),
        ],
    )
    repository = MemoryRepository()

    report = await _service(source, repository).sync()

    stored = repository.lines
    assert stored["a1"].first_entry_on == date(2026, 11, 7)
    assert stored["a1"].last_entry_on == date(2026, 11, 20)
    assert stored["a1"].entry_documents == "EA-a1"
    assert stored["b1"].reference_status == REFERENCE_FOUND
    assert (stored["b1"].original_document, stored["b1"].original_date) == (
        "ODC-35000",
        date(2026, 11, 3),
    )
    assert stored["c1"].reference_status == REFERENCE_REVIEW
    assert stored["d1"].reference_status == REFERENCE_NONE
    assert stored["d1"].last_entry_on is None
    assert report["read"] == 4 and report["with_entries"] == 2
    assert (report["references_found"], report["references_to_review"]) == (1, 1)
    # The fulfilled orders join the headers, to be found and corrected later.
    assert ("001", "ODC-35300") in repository.headers
    # Then «AGOTADO» on the lines with an entry and something pending (2026-12-18): a1.
    assert repository.shortage_runs == [("agotado", "Automático: entrada con pendiente")]
    assert report["out_of_stock_given"] == 1


async def test_the_job_reads_the_window_and_a_month_of_history_per_run() -> None:
    source = FakeSource()
    repository = MemoryRepository()

    report = await _service(source, repository).sync()

    # The window starts 44 days back (2026-10-19); the months before it are copied whole, the
    # newest first, one per run: October now, September next time (nothing read, so neither is
    # marked yet).
    assert source.line_reads[0] == (date(2026, 10, 1), date(2026, 10, 31))
    assert source.line_reads[1][0] == date(2026, 10, 19)
    assert report["months"] == [] and report["months_missing"] == 2


async def test_the_job_waits_for_the_warehouse_view() -> None:
    report = await _service(FakeSource(available=False), MemoryRepository()).sync()

    assert report["skipped"].startswith("El DWH aún no publica")
