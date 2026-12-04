"""Deleting supports in the background, without limit (2026-12-04)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.main import create_app
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.supplier_supports.application.deletion_jobs import (
    STALE_AFTER,
    DeletionJob,
    SupportDeletionJobs,
)
from app.modules.supplier_supports.application.deletions import SupportDeletionService
from tests.modules.supplier_supports.conftest import FakeManagers, person
from tests.modules.supplier_supports.test_deletions import FakeDeletions, FakeSearch

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)


class MemoryStore:
    def __init__(self) -> None:
        self.jobs: dict = {}

    async def save(self, job):
        # Through JSON, as Redis keeps it.
        self.jobs[job.id] = job.as_json()

    async def get(self, job_id):
        text = self.jobs.get(job_id)
        return DeletionJob.from_json(text) if text else None


class Later:
    """Keeps the background work to run it when the test says."""

    def __init__(self) -> None:
        self.pending: list = []

    def __call__(self, job_id, work) -> None:
        self.pending.append(work)

    async def run_all(self) -> None:
        while self.pending:
            await self.pending.pop(0)


def _jobs(found=(), repository=None, clock=lambda: NOW):
    leader = person("lider.bi@x")
    service = SupportDeletionService(
        repository or FakeDeletions(), FakeManagers([leader.email]), FakeSearch(list(found))
    )
    later, store = Later(), MemoryStore()
    return SupportDeletionJobs(service, store, start=later, clock=clock), later, store, leader


async def test_a_deletion_answers_at_once_and_runs_in_the_background() -> None:
    many = [uuid4() for _ in range(15_000)]
    jobs, later, _, leader = _jobs(found=many)

    job = await jobs.submit(leader, {}, {"supplier_codes": ["233"]}, "Limpieza total")

    assert job.status == "procesando" and job.by_filter and job.chosen == 0
    assert (await jobs.get(leader, job.id)).status == "procesando"
    await later.run_all()
    done = await jobs.get(leader, job.id)
    assert done.status == "terminada" and done.deleted == 15_000 and done.error is None


async def test_what_can_be_told_at_once_is_refused_at_once() -> None:
    jobs, later, _, leader = _jobs()

    with pytest.raises(ForbiddenError):
        await jobs.submit(person("analista@x"), {uuid4(): 1}, None, "x y z")
    with pytest.raises(InvalidInputError, match="por qué"):
        await jobs.submit(leader, {uuid4(): 1}, None, "   ")
    with pytest.raises(InvalidInputError, match="filtro"):
        await jobs.submit(leader, {}, None, "x y z")
    assert later.pending == []


async def test_a_failed_deletion_says_why_and_deleted_nothing() -> None:
    class Stale(FakeDeletions):
        async def delete_supports(self, chosen, reason, actor, now):
            raise ConflictError("Un apoyo cambió desde que lo viste; recarga y vuelve a elegir")

    jobs, later, _, leader = _jobs(repository=Stale())
    job = await jobs.submit(leader, {uuid4(): 1}, None, "Limpieza")
    await later.run_all()

    failed = await jobs.get(leader, job.id)
    assert failed.status == "fallida" and "cambió" in failed.error and failed.deleted is None


async def test_only_who_sent_it_or_an_admin_reads_it_and_a_lost_one_fails() -> None:
    moments = [NOW]
    jobs, later, _, leader = _jobs(clock=lambda: moments[0])
    job = await jobs.submit(leader, {uuid4(): 1}, None, "Limpieza")
    later.pending.pop().close()  # never runs: the restart lost it

    with pytest.raises(NotFoundError):
        await jobs.get(person("otro@x"), job.id)
    assert (await jobs.get(person("admin@x", admin=True), job.id)).id == job.id
    with pytest.raises(NotFoundError):
        await jobs.get(leader, uuid4())
    # Never run (a restart): past STALE_AFTER it shows as failed.
    moments[0] = NOW + STALE_AFTER + timedelta(seconds=1)
    lost = await jobs.get(leader, job.id)
    assert lost.status == "fallida" and "no borró" in lost.error


class AllowAll:
    async def allow_sliding_window(self, bucket, limit, window):
        return SimpleNamespace(allowed=True, count=1, retry_after=0)

    async def close(self):
        return None


def test_the_http_contract_of_a_background_deletion() -> None:
    many = [uuid4() for _ in range(2500)]
    jobs, later, _, leader = _jobs(found=many)
    app = create_app(Settings(ENVIRONMENT=Environment.TEST))
    app.dependency_overrides[get_current_principal] = lambda: leader
    container = app.state.container.v1_container
    base = "/api/v1/supplier-supports/delete/jobs"
    with (
        app.state.container.redis.override(AllowAll()),
        container.supplier_support_deletion_jobs.override(jobs),
        TestClient(app) as client,
    ):
        sent = client.post(base, json={"reason": "Limpieza", "filter": {"supplier_codes": ["2"]}})
        assert sent.status_code == 202 and sent.json()["status"] == "procesando"
        client.portal.call(later.run_all)
        body = client.get(f"{base}/{sent.json()['id']}").json()
        assert body["status"] == "terminada" and body["deleted"] == 2500
        assert client.get(f"{base}/{uuid4()}").status_code == 404
        # Nothing chosen: refused at once.
        assert client.post(base, json={"reason": "Limpieza"}).status_code in (400, 422)
    app.dependency_overrides.clear()
