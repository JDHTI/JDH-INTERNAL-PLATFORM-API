"""Nivel de servicio over HTTP with the real permission gates: who opens which view."""

from __future__ import annotations

import asyncio
from datetime import date
from io import BytesIO

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app
from app.modules.areas.application.dto import CreateAreaCommand
from app.modules.areas.application.service import AreaService
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.service_level.application.access import ServiceLevelAccess
from app.modules.service_level.application.reports import ReportService
from app.modules.service_level.application.service import ServiceLevelService
from app.modules.service_level.application.uploads import ReasonUploadService
from app.modules.service_level.infrastructure.reason_file import read_reason_workbook
from tests.modules.fakes import FakeAreaRepository, FakeDirectory
from tests.modules.service_level.fakes import (
    NOW,
    TODAY,
    FakeRepository,
    FakeSource,
    FakeStorage,
    line,
)

REAL_PERMISSION_GATES = True
BASE = "/api/v1/service-level"
PERIOD = {"since": "2026-11-01", "until": "2026-11-26"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class World:
    def __init__(self) -> None:
        self.directory = FakeDirectory()
        self.areas = AreaService(FakeAreaRepository(), self.directory)
        self.admin = self.directory.sign_in("analista.ti@jdh.com.co", admin=True)
        self.caller = self.admin
        self.repository = FakeRepository(
            (("AGOTADO PROVEEDOR", "PROVEEDOR"), ("ERROR DIGITACION", "COMERCIAL"))
        )
        self.source = FakeSource(
            line("short", order="1", ordered="10", dispatched="6", value="1000"),
            line("full", order="1", value="3000", sku="2002"),
        )
        self.started: list = []
        self.storage = FakeStorage()
        self.run(
            self.areas.create_area(
                CreateAreaCommand(slug="abastecimiento", name="Abastecimiento"), self.admin
            )
        )

    def run(self, coroutine):
        return asyncio.run(coroutine)

    def member(self, email: str, grants: list[tuple[str, str]]):
        person = self.directory.sign_in(email)
        role = self.run(self.areas.create_role("abastecimiento", f"Rol {email}", self.admin))
        self.run(self.areas.set_role_permissions("abastecimiento", role.id, grants, self.admin))
        self.run(self.areas.add_member("abastecimiento", email, role.id, self.admin))
        return person


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def client(world):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    with v1.area_service.override(world.areas), v1.user_directory.override(world.directory):
        real = v1.service_level_service()
        # The real access (the area roles above) over the doubles of the tables and the DWH.
        service = ServiceLevelService(
            world.repository,
            world.source,
            real.access,
            cuts=real.cuts,
            bands=real.bands,
            class_months=2,
            sync_days=45,
            start_date=date(2026, 9, 1),
            max_range_days=real.max_range_days,
            today=lambda: TODAY,
            clock=lambda: NOW,
            report_writer=real.report_writer,
        )
        uploads = ReasonUploadService(
            world.repository,
            real.access,
            read_reason_workbook,
            max_upload_bytes=1024 * 1024,
            start=lambda upload_id, work: world.started.append(work),
            clock=lambda: NOW,
        )
        reports = ReportService(
            service,
            world.repository,
            world.storage,
            start=lambda report_id, work: world.started.append(work),
            clock=lambda: NOW,
        )
        world.run(service.sync())
        with (
            v1.service_level_service.override(service),
            v1.service_level_upload_service.override(uploads),
            v1.service_level_report_service.override(reports),
            TestClient(app) as test_client,
        ):
            yield test_client
    app.dependency_overrides.clear()


def test_permissions_are_open_and_say_what_each_view_allows(client, world) -> None:
    world.caller = world.member("jefe@jdh.com.co", [("nivel-servicio", "read")])

    body = client.get(f"{BASE}/permissions").json()

    assert body["modules"]["nivel-servicio"] == {"can_read": True, "can_manage": False}
    assert body["modules"]["pendientes-pedidos"] == {"can_read": False, "can_manage": False}
    assert body["can_manage"] is False


def test_the_dashboard_reader_cannot_open_the_pending_lines(client, world) -> None:
    world.caller = world.member("jefe@jdh.com.co", [("nivel-servicio", "read")])

    board = client.get(f"{BASE}/dashboard", params=PERIOD)
    lines = client.get(f"{BASE}/lines", params=PERIOD)
    breakdown = client.get(f"{BASE}/dashboard/breakdown", params={**PERIOD, "dimension": "seller"})

    assert board.status_code == 200, board.text
    kpis = board.json()["kpis"]
    assert (kpis["orders"], kpis["orders_pending"], kpis["ns_orders"]) == (1, 1, "0")
    assert kpis["ns_value"] == "0.9"
    assert board.json()["bands"] == {"green_above": "0.96", "amber_from": "0.90"}
    assert breakdown.status_code == 200 and breakdown.json()["items"][0]["key"] == "v1"
    assert lines.status_code == 403
    assert client.get(f"{BASE}/reasons").status_code == 200


def test_a_reader_of_the_pending_lines_cannot_give_reasons(client, world) -> None:
    world.caller = world.member("lector@jdh.com.co", [("pendientes-pedidos", "read")])
    reason = world.repository.reason("AGOTADO PROVEEDOR")

    listing = client.get(f"{BASE}/lines", params={**PERIOD, "pending": "true"})
    refused = client.put(f"{BASE}/lines/short/reason", json={"reason_id": str(reason.id)})
    created = client.post(f"{BASE}/reasons", json={"name": "OTRO", "responsible": "COMERCIAL"})

    assert listing.status_code == 200, listing.text
    assert [item["line_key"] for item in listing.json()["items"]] == ["short"]
    assert listing.json()["kpis"]["lines"] == 1
    assert refused.status_code == 403 and created.status_code == 403


def test_a_manager_gives_reasons_and_keeps_the_catalog(client, world) -> None:
    world.caller = world.member("analista@jdh.com.co", [("pendientes-pedidos", "manage")])
    reason = world.repository.reason("AGOTADO PROVEEDOR")

    given = client.put(
        f"{BASE}/lines/short/reason", json={"reason_id": str(reason.id), "note": "lunes"}
    )
    bulk = client.put(
        f"{BASE}/lines/reason", json={"line_keys": ["full"], "reason_id": str(reason.id)}
    )
    created = client.post(f"{BASE}/reasons", json={"name": "Sin cupo", "responsible": "cartera"})
    patched = client.patch(f"{BASE}/reasons/{created.json()['id']}", json={"is_active": False})
    by_reason = client.get(f"{BASE}/lines", params={**PERIOD, "reason": str(reason.id)})
    without = client.get(f"{BASE}/lines", params={**PERIOD, "reason": "none"})

    assert given.status_code == 200, given.text
    assert given.json()["reason"]["responsible"] == "PROVEEDOR"
    assert given.json()["note"] == "lunes"
    # The served line takes no reason.
    assert bulk.status_code == 422
    assert created.status_code == 201 and created.json()["name"] == "SIN CUPO"
    assert patched.json()["is_active"] is False
    assert by_reason.json()["total"] == 1 and without.json()["total"] == 1
    assert client.get(f"{BASE}/lines", params={**PERIOD, "reason": "x"}).status_code == 422


def test_the_options_pareto_and_classes_answer(client, world) -> None:
    world.caller = world.member("jefe@jdh.com.co", [("nivel-servicio", "read")])

    options = client.get(f"{BASE}/options", params=PERIOD).json()
    pareto = client.get(f"{BASE}/pareto", params={**PERIOD, "kind": "producto"})
    one = client.get(f"{BASE}/pareto", params={**PERIOD, "kind": "producto", "sku": "2002"})
    elsewhere = client.get(f"{BASE}/pareto", params={**PERIOD, "kind": "cliente", "co": "001"})
    classes = client.get(f"{BASE}/classes").json()
    recompute = client.post(f"{BASE}/classes/recompute")

    assert options["cos"] == [{"code": "003", "name": "CENTRO"}]
    assert options["responsibles"] == ["COMERCIAL", "PROVEEDOR"]
    assert pareto.status_code == 200, pareto.text
    body = pareto.json()
    assert body["items"] == 2 and [item["klass"] for item in body["classes"]] == list("ABCD")
    # Nothing was ranked (no closed months in the doubles): every product is D.
    assert body["classes"][3]["items"] == 2 and float(body["classes"][3]["value"]) == 4000
    assert one.json()["items"] == 1 and elsewhere.json()["items"] == 0
    assert (classes["window_from"], classes["window_to"]) == ("2026-09-01", "2026-10-31")
    assert classes["cuts"] == {"a": "0.80", "b": "0.95", "c": "0.99"}
    assert recompute.status_code == 403


def test_a_manager_uploads_the_area_workbook(client, world) -> None:
    world.caller = world.member("analista@jdh.com.co", [("pendientes-pedidos", "manage")])
    book = openpyxl.Workbook()
    book.active.title = "Nivel de servicio"
    book.active.append(("C.O.", "Fecha", "Nro documento", "Referencia", "MOTIVO", "RESPONSABLE"))
    book.active.append(("003", "20/11/2026", "PV-0001", "1001", "AGOTADO PROVEEDOR", "PROVEEDOR"))
    buffer = BytesIO()
    book.save(buffer)
    files = {"file": ("PEDIDOS 10-2026.xlsx", buffer.getvalue(), XLSX)}

    accepted = client.post(f"{BASE}/reasons/upload", params={"apply": "true"}, files=files)
    world.run(world.started.pop())
    done = client.get(f"{BASE}/reasons/uploads/{accepted.json()['id']}")
    listed = client.get(f"{BASE}/reasons/uploads")
    lines = client.get(f"{BASE}/lines", params={**PERIOD, "pending": "true"}).json()

    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "procesando" and accepted.json()["apply"] is True
    assert done.json()["status"] == "terminada"
    assert done.json()["report"]["assigned"] == 1 and done.json()["report"]["rows"] == 1
    assert [item["id"] for item in listed.json()] == [accepted.json()["id"]]
    assert lines["items"][0]["reason"]["name"] == "AGOTADO PROVEEDOR"


def test_a_reader_cannot_upload_and_filters_by_reference_and_class(client, world) -> None:
    world.caller = world.member("lector@jdh.com.co", [("pendientes-pedidos", "read")])
    files = {"file": ("pedidos.xlsx", b"x", XLSX)}

    refused = client.post(f"{BASE}/reasons/upload", files=files)
    by_sku = client.get(f"{BASE}/lines", params={**PERIOD, "sku": "2002"}).json()
    as_d = client.get(f"{BASE}/lines", params={**PERIOD, "product_class": "D"}).json()
    none = client.get(f"{BASE}/lines", params={**PERIOD, "product_class": "none"})

    assert refused.status_code == 403
    assert [item["line_key"] for item in by_sku["items"]] == ["full"]
    assert as_d["total"] == 2 and as_d["items"][0]["product_class"] == "D"
    assert none.status_code == 422


def test_the_report_is_asked_polled_and_downloaded(client, world) -> None:
    world.caller = world.member("jefe@jdh.com.co", [("nivel-servicio", "read")])
    refused = client.post(f"{BASE}/lines/export", params=PERIOD)
    world.caller = world.member("lector@jdh.com.co", [("pendientes-pedidos", "read")])

    asked = client.post(f"{BASE}/lines/export", params={**PERIOD, "pending": "true"})
    early = client.get(f"{BASE}/lines/exports/{asked.json()['id']}/file")
    world.run(world.started.pop())
    done = client.get(f"{BASE}/lines/exports/{asked.json()['id']}")
    listed = client.get(f"{BASE}/lines/exports")
    report = client.get(f"{BASE}/lines/exports/{asked.json()['id']}/file")

    assert refused.status_code == 403
    assert asked.status_code == 202, asked.text
    assert asked.json()["status"] == "procesando" and asked.json()["filters"] == {"pending": True}
    assert early.status_code == 404
    assert done.json()["status"] == "terminado" and done.json()["lines"] == 1
    assert [item["id"] for item in listed.json()] == [asked.json()["id"]]
    assert report.status_code == 200 and report.headers["content-type"].startswith(XLSX)
    assert (
        "Nivel%20de%20servicio%2001-11-2026%20a%2026-11-2026.xlsx"
        in (report.headers["content-disposition"])
    )
    detail = openpyxl.load_workbook(BytesIO(report.content))["Detalle"]
    assert detail.max_row == 2


def test_a_period_too_long_is_a_422(client) -> None:
    response = client.get(
        f"{BASE}/dashboard", params={"since": "2024-01-01", "until": "2026-11-26"}
    )

    assert response.status_code == 422


def test_the_daily_job_is_wired_and_the_service_builds() -> None:
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    v1 = app.state.container.v1_container

    assert "service-level-sync" in v1.job_handlers()
    service = v1.service_level_service()
    assert isinstance(service.access, ServiceLevelAccess)
    assert service.source.view == "pedidos_venta_lineas"
    assert service.source.document_types == ["PV", "PVR"]
    assert (service.start_date, service.backfill_months) == (date(2024, 1, 1), 6)
    assert v1.service_level_upload_service().max_upload_bytes == 60 * 1024 * 1024
