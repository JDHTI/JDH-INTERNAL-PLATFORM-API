"""The service of Nivel de servicio with doubles: the job, the reasons and the figures."""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import openpyxl
import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.service_level.application.reports import ReportService
from app.modules.service_level.domain.entities import LineFilters
from tests.modules.service_level.fakes import (
    DAY,
    NOW,
    FakeRepository,
    FakeSource,
    FakeStorage,
    line,
    make_service,
)

PERSON = Principal(uuid4(), "abastecimiento@jdh.com.co", "Abastecimiento", False)
REASONS = (("AGOTADO PROVEEDOR", "PROVEEDOR"), ("ERROR DIGITACION", "COMERCIAL"))
NOVEMBER = LineFilters(since=date(2026, 11, 1), until=date(2026, 11, 26))


def world(*lines, **options):
    repository = FakeRepository(REASONS)
    source = FakeSource(*lines)
    return make_service(repository, source, **options), repository, source


async def test_the_first_run_copies_whole_months_then_the_last_days() -> None:
    service, repository, source = world(
        line("sep", day=date(2026, 9, 10), value="500", sku="2"),
        line("oct", day=date(2026, 10, 5), value="1500"),
        line("nov", day=DAY, ordered="10", dispatched="6"),
    )

    report = await service.sync()

    # The months before the 45 days, the most recent first, then the window by month.
    assert source.reads == [
        (date(2026, 10, 1), date(2026, 10, 31)),
        (date(2026, 9, 1), date(2026, 9, 30)),
        (date(2026, 10, 13), date(2026, 10, 31)),
        (date(2026, 11, 1), date(2026, 11, 26)),
    ]
    assert report["read"] == 3 and report["upserted"] == 3
    assert report["months"] == ["2026-10", "2026-09"] and report["months_missing"] == 0
    assert set(repository.stored) == {"sep", "oct", "nov"}
    assert set(repository.months) == {date(2026, 10, 1), date(2026, 9, 1)}
    # The closed months (September, October) are classified on the first run.
    assert report["classes"]["producto"]["A"] == 1
    assert repository.runs[0].period_from == date(2026, 9, 1)


async def test_the_history_goes_back_a_few_months_per_run() -> None:
    service, repository, source = world(
        *(line(f"m{month}", day=date(2026, month, 3)) for month in range(1, 11)),
        start_date=date(2026, 1, 1),
        backfill_months=4,
    )

    first = await service.sync()
    second = await service.sync()
    third = await service.sync()

    assert first["months"] == ["2026-10", "2026-09", "2026-08", "2026-07"]
    assert first["months_missing"] == 6
    assert second["months"] == ["2026-06", "2026-05", "2026-04", "2026-03"]
    assert third["months"] == ["2026-02", "2026-01"] and third["months_missing"] == 0
    assert len(repository.stored) == 10


async def test_later_runs_reread_45_days_and_classify_once_a_month() -> None:
    service, repository, source = world(
        line("sep", day=date(2026, 9, 3)), line("oct", day=date(2026, 10, 3)), line("nov", day=DAY)
    )
    await service.sync()
    source.reads.clear()

    report = await service.sync()

    assert source.reads == [
        (date(2026, 10, 13), date(2026, 10, 31)),
        (date(2026, 11, 1), date(2026, 11, 26)),
    ]
    assert report["months"] == [] and report["classes"] is None and len(repository.runs) == 1


async def test_a_line_gone_from_the_warehouse_goes_unless_it_has_a_reason() -> None:
    service, repository, source = world(
        line("kept", ordered="10", dispatched="4"), line("gone", ordered="5", dispatched="1")
    )
    await service.sync()
    await service.set_reason(PERSON, ["kept"], repository.reason("AGOTADO PROVEEDOR").id, None)
    source.rows = [line("other")]
    repository.synced = dict.fromkeys(repository.synced, repository.synced["kept"].replace(hour=1))

    report = await service.sync()

    assert report["removed"] == 1 and report["voided"] == 1
    assert "gone" not in repository.stored and "kept" in repository.voided
    totals = (await service.lines(NOVEMBER, "date", False, 1, 50)).kpis.totals
    assert totals.lines == 1


async def test_an_empty_read_keeps_the_copy() -> None:
    service, repository, source = world(line("a"))
    await service.sync()
    source.rows = []

    report = await service.sync()

    assert report["removed"] == 0 and "a" in repository.stored


async def test_the_job_waits_for_the_warehouse_view() -> None:
    service, repository, source = world(line("a"))
    source.is_available = False

    report = await service.sync()

    assert report["skipped"] and not repository.stored and not source.reads


async def test_only_pending_lines_take_a_reason_and_a_manager_gives_it() -> None:
    service, repository, _ = world(
        line("short", ordered="10", dispatched="7"), line("full", ordered="3", dispatched="3")
    )
    await service.sync()
    reason = repository.reason("AGOTADO PROVEEDOR")

    rows = await service.set_reason(PERSON, ["short"], reason.id, "  llega   el lunes ")

    assert rows[0].reason == reason and rows[0].note == "llega el lunes"
    with pytest.raises(InvalidInputError):
        await service.set_reason(PERSON, ["full"], reason.id, None)
    with pytest.raises(NotFoundError):
        await service.set_reason(PERSON, ["nope"], reason.id, None)
    cleared = await service.set_reason(PERSON, ["short"], None, None)
    assert cleared[0].reason is None
    reader = make_service(repository, manage=False)
    with pytest.raises(ForbiddenError):
        await reader.set_reason(PERSON, ["short"], reason.id, None)


async def test_an_inactive_reason_is_not_given() -> None:
    service, repository, _ = world(line("short", ordered="10", dispatched="7"))
    await service.sync()
    reason = repository.reason("ERROR DIGITACION")
    await service.update_reason(PERSON, reason.id, is_active=False)

    with pytest.raises(InvalidInputError):
        await service.set_reason(PERSON, ["short"], reason.id, None)


async def test_the_reasons_catalog_is_kept_by_the_managers() -> None:
    service, repository, _ = world()

    created = await service.create_reason(PERSON, " pedido   sin cupo ", "cartera")
    renamed = await service.update_reason(PERSON, created.id, responsible="tesoreria")

    assert (created.name, created.code, created.sort_order) == (
        "PEDIDO SIN CUPO",
        "pedido-sin-cupo",
        30,
    )
    assert renamed.responsible == "TESORERIA"
    assert await service.responsibles() == ["COMERCIAL", "PROVEEDOR", "TESORERIA"]
    with pytest.raises(ConflictError):
        await service.create_reason(PERSON, "Agotado proveedor", "PROVEEDOR")
    with pytest.raises(ConflictError):
        await service.update_reason(PERSON, created.id, name="error digitacion")
    with pytest.raises(InvalidInputError):
        await service.create_reason(PERSON, "   ", "PROVEEDOR")
    with pytest.raises(ForbiddenError):
        await make_service(repository, manage=False).create_reason(PERSON, "OTRO", "COMERCIAL")


async def test_the_dashboard_sums_by_co_day_and_responsible() -> None:
    service, repository, _ = world(
        line("a1", order="1", co="003", ordered="10", dispatched="5", value="1000"),
        line("a2", order="1", co="003", value="1000"),
        line("b1", order="2", co="001", day=date(2026, 11, 21), value="2000"),
    )
    await service.sync()
    await service.set_reason(PERSON, ["a1"], repository.reason("AGOTADO PROVEEDOR").id, None)

    board = await service.dashboard(NOVEMBER)

    assert board.kpis.totals.orders == 2 and board.kpis.totals.orders_pending == 1
    assert board.kpis.totals.value_pending == Decimal(500)
    assert board.kpis.ns_value == Decimal("0.875")
    assert [(item.group.key, item.kpis.ns_orders) for item in board.by_co] == [
        ("001", 1),
        ("003", 0),
    ]
    assert [day for day, _ in board.daily] == [DAY, date(2026, 11, 21)]
    assert [(g.name, g.totals.value_pending) for g in board.by_responsible] == [
        ("PROVEEDOR", Decimal(500))
    ]


async def test_the_period_and_the_kpis_go_by_the_fulfilled_day() -> None:
    # Placed in October, dispatched and fulfilled in November (2026-12-02).
    service, _, _ = world(
        line("late", order="1", day=date(2026, 10, 30), fulfilled=date(2026, 11, 3)),
        line("same", order="2", day=date(2026, 11, 4), fulfilled=date(2026, 11, 4)),
    )
    await service.sync()
    october = LineFilters(since=date(2026, 10, 1), until=date(2026, 10, 31))

    board = await service.dashboard(NOVEMBER)
    page = await service.lines(NOVEMBER, "order_date", False, 1, 50)

    assert board.kpis.totals.orders == 2
    assert [day for day, _ in board.daily] == [date(2026, 11, 3), date(2026, 11, 4)]
    assert (await service.dashboard(october)).kpis.totals.orders == 0
    assert [row.line.line_key for row in page.items] == ["late", "same"]
    assert page.items[0].line.fulfilled_on == date(2026, 11, 3)


async def test_the_report_has_the_kpis_and_every_line() -> None:
    service, repository, _ = world(
        line("short", order="1", ordered="10", dispatched="6", value="1000"),
        line("full", order="1", value="3000", sku="2002"),
        line("other", order="2", co="001", value="500"),
    )
    await service.sync()
    await service.set_reason(PERSON, ["short"], repository.reason("AGOTADO PROVEEDOR").id, "lunes")

    name, content, lines = await service.report(NOVEMBER)
    assert lines == 3
    pending_only = await service.report(
        LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, pending=True)
    )

    assert name == "Nivel de servicio 01-11-2026 a 26-11-2026.xlsx"
    book = openpyxl.load_workbook(io.BytesIO(content))
    assert book.sheetnames == ["Resumen", "Detalle"]
    summary = [[cell.value for cell in row] for row in book["Resumen"].iter_rows()]
    value_row = next(row for row in summary if row[0] == "Valor")
    assert value_row[1:4] == [4500, 400, pytest.approx(1 - 400 / 4500)]
    assert any(row[0] == "001 - ANTIOQUIA" for row in summary)
    detail = list(book["Detalle"].iter_rows(values_only=True))
    assert detail[0][:4] == ("C.O.", "Nombre C.O.", "Fecha pedido", "Fecha cumplido")
    assert len(detail) == 4
    short = next(row for row in detail[1:] if row[13] == 4)
    assert short[20:23] == ("AGOTADO PROVEEDOR", "PROVEEDOR", "lunes")
    assert len(list(openpyxl.load_workbook(io.BytesIO(pending_only[1]))["Detalle"].rows)) == 2


async def test_the_summary_of_a_pending_report_measures_every_line() -> None:
    # 2026-12-16: the «Resumen» of a pending-only report showed 0 % in orders and lines.
    service, repository, _ = world(
        line("short", order="1", ordered="10", dispatched="6", value="1000"),
        line("full", order="1", value="3000", sku="2002"),
        line("other", order="2", co="001", value="500"),
    )
    await service.sync()
    await service.set_reason(PERSON, ["short"], repository.reason("AGOTADO PROVEEDOR").id, None)

    for narrowed in (
        LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, pending=True),
        LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, responsible="PROVEEDOR"),
    ):
        _, content, lines = await service.report(narrowed)

        assert lines == 1
        book = openpyxl.load_workbook(io.BytesIO(content))
        summary = [[cell.value for cell in row] for row in book["Resumen"].iter_rows()]
        rows = {row[0]: row[1:4] for row in summary}
        assert rows["Pedidos"] == [2, 1, pytest.approx(0.5)]
        assert rows["Líneas"] == [3, 1, pytest.approx(1 - 1 / 3)]
        assert rows["Valor"] == [4500, 400, pytest.approx(1 - 400 / 4500)]
        assert any(str(row[0]).startswith("Filtros: el nivel de servicio") for row in summary)
        assert len(list(book["Detalle"].rows)) == 2


async def test_a_report_too_large_asks_to_narrow(monkeypatch) -> None:
    service, _, _ = world(line("a"), line("b", order="2"))
    await service.sync()
    monkeypatch.setattr("app.modules.service_level.application.service.MAX_REPORT_LINES", 1)

    with pytest.raises(InvalidInputError, match="acota"):
        await service.report(NOVEMBER)


async def test_a_report_is_written_in_the_background_kept_and_forgotten(monkeypatch) -> None:
    service, repository, _ = world(line("a"), line("b", order="2", ordered="5", dispatched="1"))
    await service.sync()
    storage = FakeStorage()
    started: list = []
    clock = [NOW]
    reports = ReportService(
        service,
        repository,
        storage,
        start=lambda report_id, work: started.append(work),
        clock=lambda: clock[0],
    )
    other = Principal(uuid4(), "otra@jdh.com.co", "Otra", False)
    pending = LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, pending=True, co="003")

    asked = await reports.request(PERSON, pending)
    with pytest.raises(NotFoundError):
        await reports.file(PERSON, asked.id)
    await started.pop()
    done = await reports.get(PERSON, asked.id)
    name, content = await reports.file(PERSON, asked.id)

    assert asked.status == "procesando" and asked.filters == {"co": "003", "pending": True}
    assert (done.status, done.lines) == ("terminado", 1) and done.size_bytes == len(content)
    assert name == "Nivel de servicio 01-11-2026 a 26-11-2026.xlsx"
    assert [item.id for item in await reports.list(PERSON)] == [asked.id]
    assert await reports.list(other) == []
    with pytest.raises(ForbiddenError):
        await reports.get(other, asked.id)

    monkeypatch.setattr("app.modules.service_level.application.service.MAX_REPORT_LINES", 0)
    failed = await reports.request(PERSON, NOVEMBER)
    await started.pop()
    assert (await reports.get(PERSON, failed.id)).error.startswith("El reporte pasa de")

    lost = await reports.request(PERSON, NOVEMBER)
    started.pop().close()  # the process died before writing it
    clock[0] = NOW + timedelta(hours=1)
    assert (await reports.get(PERSON, lost.id)).status == "fallido"

    clock[0] = NOW + timedelta(days=8)
    await reports.request(PERSON, NOVEMBER)
    started.pop().close()
    assert asked.id not in repository.report_rows and not storage.objects


async def test_a_breakdown_groups_and_checks_its_arguments() -> None:
    service, _, _ = world(
        line("a", supplier=("8", "TEAM FOODS"), value="300", ordered="3", dispatched="2"),
        line("b", supplier=("50", "ASCENDER S.A."), value="900"),
    )
    await service.sync()

    page = await service.breakdown(NOVEMBER, "supplier", "value", True, 1, 50)

    assert [(g.key, g.totals.value_served) for g in page.items] == [
        ("50", Decimal(900)),
        ("8", Decimal(200)),
    ]
    with pytest.raises(InvalidInputError):
        await service.breakdown(NOVEMBER, "planet", "value", True, 1, 50)
    with pytest.raises(InvalidInputError):
        await service.breakdown(NOVEMBER, "supplier", "rank", True, 1, 50)


async def test_the_period_is_the_current_month_by_default_and_has_a_limit() -> None:
    service, _, _ = world()

    assert service.period(None, None) == (date(2026, 11, 1), date(2026, 11, 26))
    assert service.period(date(2026, 10, 5), None) == (date(2026, 10, 5), date(2026, 11, 26))
    with pytest.raises(InvalidInputError):
        service.period(date(2026, 11, 20), date(2026, 11, 1))
    with pytest.raises(InvalidInputError):
        service.period(date(2024, 1, 1), date(2026, 11, 1))


async def test_the_classes_join_the_lines_and_feed_the_pareto() -> None:
    service, _, _ = world(
        line("big", day=date(2026, 10, 3), sku="1", value="800", nit="1"),
        line("small", day=date(2026, 10, 3), sku="2", value="200", nit="2"),
        line("now", sku="1", nit="2", ordered="2", dispatched="1"),
    )
    await service.sync()

    page = await service.lines(NOVEMBER, "date", False, 1, 50)
    by_class = LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, customer_class="D")
    customers = await service.lines(by_class, "date", False, 1, 50)

    # 800 of 1000 is exactly 80 %: still A; the customer with the last 20 % is D.
    assert (page.items[0].product_class, page.items[0].customer_class) == ("A", "D")
    assert customers.total == 1
    with pytest.raises(ForbiddenError):
        await make_service(manage=False).recompute_classes(PERSON)


async def test_an_item_the_ranking_did_not_reach_is_d() -> None:
    service, _, _ = world(
        line("ranked", day=date(2026, 10, 3), sku="1", value="800", nit="1"),
        line("new", sku="99", nit="77"),
    )
    await service.sync()

    row = (await service.lines(NOVEMBER, "date", False, 1, 50)).items[0]
    as_d = LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, product_class="D")

    assert (row.line.sku, row.product_class, row.customer_class) == ("99", "D", "D")
    assert (await service.lines(as_d, "date", False, 1, 50)).total == 1
    classes = await service.breakdown(NOVEMBER, "product_class", "value", True, 1, 10)
    assert [group.key for group in classes.items] == ["D"]


async def test_the_pareto_follows_the_filters() -> None:
    service, _, _ = world(
        line("big", day=date(2026, 10, 3), sku="1", value="800", nit="1"),
        line("small", day=date(2026, 10, 3), sku="2", value="200", nit="2"),
        line("a", sku="1", value="600"),
        line("b", sku="2", value="300", supplier=("50", "ASCENDER S.A.")),
        line("c", sku="3", value="100", co="001"),
    )
    await service.sync()

    every = await service.pareto(NOVEMBER, "producto")
    centro = await service.pareto(
        LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, co="003"), "producto"
    )
    ascender = await service.pareto(
        LineFilters(since=NOVEMBER.since, until=NOVEMBER.until, supplier="50"), "producto"
    )

    shares = {item.klass: (item.items, item.value) for item in every.classes}
    assert every.items == 3 and every.points[-1].value == 1
    assert shares == {
        "A": (1, Decimal(600)),
        "B": (0, Decimal(0)),
        "C": (0, Decimal(0)),
        # The second product ranked D in its C.O.; the one of Antioquia was never ranked.
        "D": (2, Decimal(400)),
    }
    assert centro.items == 2 and ascender.items == 1
    assert [item.items for item in ascender.classes] == [0, 0, 0, 1]
    with pytest.raises(InvalidInputError):
        await service.pareto(NOVEMBER, "planeta")


async def test_lines_sold_at_one_peso_or_less_take_the_promotional_reason() -> None:
    repository = FakeRepository((*REASONS, ("PROMOCIONAL", "COMERCIAL")))
    source = FakeSource(
        # The area's examples: 9 units at $0 and 1 unit at $1, nothing dispatched.
        line("gift", ordered="9", dispatched="0", value="0"),
        line("one-peso", ordered="1", dispatched="0", value="1"),
        line("sold", ordered="1", dispatched="0", value="5000"),
        line("cheap-many", ordered="10", dispatched="4", value="10"),
        # Served in full: no reason to give.
        line("served", ordered="3", dispatched="3", value="0"),
        line("already", ordered="2", dispatched="0", value="0"),
    )
    service = make_service(repository, source)
    await service.sync()
    agotado = repository.reason("AGOTADO PROVEEDOR")
    await repository.set_reasons(["already"], agotado.id, None, PERSON.email, NOW)
    repository.line_reasons.pop("gift")

    report = await service.sync()

    promotional = repository.reason("PROMOCIONAL")
    given = {key for key, value in repository.line_reasons.items() if value[0] == promotional.id}
    assert given == {"gift", "one-peso", "cheap-many"}
    assert report["promotional"] == 1
    # A reason someone gave is never replaced.
    assert repository.line_reasons["already"][0] == agotado.id
    assert repository.line_reasons["gift"][2] == "Automático: valor unitario ≤ $1"
