"""The bulk load of supports in the background (2026-12-04): the upload answers at once and
the job ends with the same report the direct load gives, or with the reason it failed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.supplier_supports.application.bulk_jobs import (
    DONE,
    FAILED,
    PROCESSING,
    BulkJob,
    BulkOptions,
    SupportBulkJobs,
)
from tests.modules.supplier_supports.conftest import person
from tests.modules.supplier_supports.test_bulk import GENERAL


class MemoryStore:
    def __init__(self) -> None:
        self.jobs: dict = {}

    async def save(self, job: BulkJob) -> None:
        # As Redis keeps it: through its JSON.
        self.jobs[job.id] = job.as_json()

    async def get(self, job_id):
        text = self.jobs.get(job_id)
        return BulkJob.from_json(text) if text else None


class Later:
    """Holds the background work until the test runs it."""

    def __init__(self) -> None:
        self.work: list = []

    def __call__(self, job_id, work) -> None:
        self.work.append(work)

    async def run(self) -> None:
        while self.work:
            await self.work.pop(0)


def options(**values) -> BulkOptions:
    base = dict(
        apply=False,
        supplier_code=None,
        sheet=None,
        defaults={},
        column_map={},
        expire_missing=False,
        on_overlap=None,
        groups=False,
        # Their rows carry no NIT: confirmed global supports (2026-12-18).
        confirm_global=True,
    )
    return BulkOptions(**{**base, **values})


@pytest.fixture
def later() -> Later:
    return Later()


@pytest.fixture
def jobs(bulk, later) -> SupportBulkJobs:
    return SupportBulkJobs(bulk, MemoryStore(), start=later)


async def test_the_upload_answers_at_once_and_the_job_ends_with_the_report(
    jobs, later, repo, manager
) -> None:
    job = await jobs.submit(manager, "apoyos.csv", GENERAL.encode(), options())

    assert job.status == PROCESSING and job.created_by == manager.email
    assert (await jobs.get(manager, job.id)).status == PROCESSING
    await later.run()

    done = await jobs.get(manager, job.id)
    assert done.status == DONE and done.finished_at is not None and done.error is None
    assert done.report["rows_read"] == 2 and done.report["valid"] == 2
    assert done.report["applied"] is False and done.report["preview"][0]["product_sku"] == "1128"
    # A simulation writes nothing.
    assert repo.items == {}


async def test_an_applied_job_writes_the_supports(jobs, later, repo, manager) -> None:
    job = await jobs.submit(manager, "apoyos.csv", GENERAL.encode(), options(apply=True))
    await later.run()

    done = await jobs.get(manager, job.id)
    assert done.status == DONE and done.report["applied"] is True
    assert len(done.report["created"]) == 2 and len(repo.items) == 2


async def test_a_file_the_load_refuses_ends_failed_with_its_reason(jobs, later, manager) -> None:
    job = await jobs.submit(manager, "apoyos.csv", b"Sin,encabezados\n1,2\n", options())
    await later.run()

    failed = await jobs.get(manager, job.id)
    assert failed.status == FAILED and failed.report is None
    assert failed.error and "encabezado" in failed.error.lower()


async def test_what_can_be_told_at_once_is_refused_at_once(jobs, later) -> None:
    with pytest.raises(ForbiddenError):
        await jobs.submit(person("otro@jdh.com.co"), "a.csv", GENERAL.encode(), options())
    manager = person("comercial@jdh.com.co")
    with pytest.raises(InvalidInputError, match="vacío"):
        await jobs.submit(manager, "a.csv", b"", options())
    jobs.bulk.max_upload_bytes = 10
    with pytest.raises(InvalidInputError, match="máximo"):
        await jobs.submit(manager, "a.csv", GENERAL.encode(), options())
    assert later.work == []


async def test_only_who_sent_it_reads_it_and_a_lost_one_shows_failed(bulk, later, manager) -> None:
    now = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
    clock = [now]
    jobs = SupportBulkJobs(bulk, MemoryStore(), start=later, clock=lambda: clock[0])
    job = await jobs.submit(manager, "apoyos.csv", GENERAL.encode(), options())

    with pytest.raises(NotFoundError):
        await jobs.get(person("otro@jdh.com.co"), job.id)
    with pytest.raises(NotFoundError):
        await jobs.get(manager, uuid4())
    # Never run (a restart): after 15 minutes it is failed, to upload again.
    clock[0] = now + timedelta(minutes=16)
    lost = await jobs.get(manager, job.id)
    assert lost.status == FAILED and "interrumpió" in (lost.error or "")
