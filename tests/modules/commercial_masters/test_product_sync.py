"""«Actualizar productos» in the products master (2026-12-22): the copy from the DWH on demand."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.errors import ConflictError, ForbiddenError
from app.main import create_app
from app.modules.areas.infrastructure.policies import PermissionPolicy
from app.modules.commercial_masters.application.product_sync import ProductSyncService
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.jobs.domain.entities import JobRun
from app.modules.jobs.domain.registry import JOBS_BY_KEY, RunStatus, Trigger
from tests.modules.commercial_budget.fakes import Policy
from tests.modules.commercial_masters.test_price_changes import World
from tests.modules.fakes import principal

REAL_PERMISSION_GATES = True
URL = "/api/v1/commercial/products/sync"
NOW = datetime(2026, 12, 22, 15, tzinfo=UTC)
MANAGER = principal("bi@jdh.com.co")
READER = principal("lector@jdh.com.co")


class FakeJobs:
    """The background jobs: one open run at a time."""

    def __init__(self) -> None:
        self.runs: list[JobRun] = []

    async def request_run(self, key, triggered_by) -> JobRun:
        if any(run.finished_at is None for run in self.runs):
            raise ConflictError("Esa tarea ya está en cola o en curso")
        run = JobRun(uuid4(), key, Trigger.MANUAL, RunStatus.QUEUED, NOW, triggered_by=triggered_by)
        self.runs.append(run)
        return run

    async def history(self, job, limit) -> list[JobRun]:
        return [run for run in reversed(self.runs) if run.job == job][:limit]


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs()


async def test_a_manager_copies_only_the_products(jobs) -> None:
    service = ProductSyncService(jobs, Policy(managers={MANAGER.email}))

    run = await service.start(MANAGER)

    assert run.job == "commercial-sync-products" and run.job in JOBS_BY_KEY
    assert run.triggered_by == MANAGER.email and await service.latest() == run
    with pytest.raises(ConflictError, match="Ya se están actualizando los productos"):
        await service.start(MANAGER)
    with pytest.raises(ForbiddenError):
        await service.start(READER)
    assert len(jobs.runs) == 1


async def test_the_reason_is_told_when_the_jobs_are_off(jobs) -> None:
    async def off(key, triggered_by):
        raise ConflictError("Las tareas en segundo plano están apagadas (JOBS_ENABLED)")

    jobs.request_run = off
    with pytest.raises(ConflictError, match="apagadas"):
        await ProductSyncService(jobs, Policy(managers={MANAGER.email})).start(MANAGER)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def client(world, jobs):
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: world.caller
    v1 = app.state.container.v1_container
    service = ProductSyncService(jobs, PermissionPolicy(world.areas, None, "maestros"))
    with (
        v1.area_service.override(world.areas),
        v1.user_directory.override(world.directory),
        v1.product_sync_service.override(service),
        TestClient(app) as test_client,
    ):
        yield test_client
    app.dependency_overrides.clear()


def test_the_button_queues_the_copy_and_follows_it(client, world, jobs) -> None:
    world.caller = world.admin
    assert client.get(URL).json() is None

    started = client.post(URL)
    assert started.status_code == 202
    assert started.json()["status"] == "queued" and started.json()["products"] is None
    assert client.post(URL).status_code == 409

    jobs.runs[-1] = JobRun(
        jobs.runs[-1].id,
        "commercial-sync-products",
        Trigger.MANUAL,
        RunStatus.SUCCESS,
        NOW,
        finished_at=NOW,
        triggered_by="analista.ti@jdh.com.co",
        detail={
            "masters": [
                {"master": "commercial_suppliers", "upserted": 300, "deactivated": 1},
                {"master": "products", "read": 28024, "upserted": 28024, "deactivated": 3},
            ]
        },
    )
    found = client.get(URL).json()
    assert found["status"] == "success" and found["products"] == 28024
    assert found["deactivated"] == 3 and found["finished_at"] is not None


def test_a_reader_sees_the_last_copy_but_does_not_start_one(client, world, jobs) -> None:
    world.caller, _ = world.member("lector@jdh.com.co", [("cotizador", "manage")])
    assert client.get(URL).status_code == 200
    assert client.post(URL).status_code == 403 and jobs.runs == []
    world.caller = world.directory.sign_in("externo@jdh.com.co")
    assert client.get(URL).status_code == 403 and client.post(URL).status_code == 403
