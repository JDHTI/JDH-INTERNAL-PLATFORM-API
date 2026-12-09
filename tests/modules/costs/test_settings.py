"""«Ajuste de criterios» (2026-12-09): the novelty threshold of the entries (±1 % by
default) and the reclassification of the kept novelties when it changes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.costs.application.access import CostAccess
from app.modules.costs.application.novelties import NoveltyService
from app.modules.costs.application.settings import (
    COSTS_PARAMETER,
    NOVELTY_THRESHOLD,
    CostsSettingsService,
)
from app.modules.costs.domain.entries import entry_status
from app.modules.costs.domain.novelties import (
    AWAITING_CREDIT_NOTE,
    DIFFERENCE,
    EVENT_RECLASSIFIED,
    NO_LONGER,
    PENDING,
    RESOLVED,
    KeptDifference,
    NoveltyState,
    reclassified,
)
from app.modules.identity.domain.principal import Principal
from tests.modules.costs.fakes import (
    NOW,
    TODAY,
    FakeGuard,
    FakeIncrement,
    FakeNoveltyRepository,
    FakePolicy,
    FakeSettingsStore,
    FakeSource,
    FakeStorage,
    line,
)

D = Decimal
PERSON = Principal(uuid4(), "costos@jdh.com.co", "Costos", False)


def state(kind=DIFFERENCE, *, needs=None, voided=False) -> NoveltyState:
    return NoveltyState(uuid4(), "k", kind, voided, PENDING, needs, False)


def access(manage: bool = True, read: bool = True) -> CostAccess:
    return CostAccess(
        FakePolicy(), FakePolicy(), FakePolicy(), FakePolicy(), FakePolicy(manage, read)
    )


def settings(repository=None, *, manage=True, read=True, store=None) -> CostsSettingsService:
    return CostsSettingsService(
        store or FakeSettingsStore(),
        access(manage, read),
        repository or FakeNoveltyRepository(),
        increment=FakeIncrement("0.004"),
        clock=lambda: NOW,
    )


def test_one_percent_either_way_is_correct() -> None:
    threshold = D("0.01")

    assert entry_status(D("101"), D("100"), threshold) == "ok"
    assert entry_status(D("99"), D("100"), threshold) == "ok"
    assert entry_status(D("101.01"), D("100"), threshold) == "novedad"
    assert entry_status(D("98.9"), D("100"), threshold) == "novedad"


def test_a_new_threshold_moves_the_kept_lines_across_it() -> None:
    within = KeptDifference(state(), D("0.008"))
    with_reason = KeptDifference(state(needs=True), D("-0.005"))
    beyond = KeptDifference(state(NO_LONGER), D("0.03"))
    unmoved = KeptDifference(state(), D("0.05"))
    voided = KeptDifference(state(voided=True), D("0.001"))
    without_quotation = KeptDifference(state(), None)

    changes = reclassified(
        [within, with_reason, beyond, unmoved, voided, without_quotation], D("0.01")
    )

    by_id = {change.id: change for change in changes}
    assert set(by_id) == {within.state.id, with_reason.state.id, beyond.state.id}
    assert (by_id[within.state.id].kind, by_id[within.state.id].status) == (NO_LONGER, RESOLVED)
    # A reason someone gave keeps deciding: its credit note is still awaited.
    assert by_id[with_reason.state.id].status == AWAITING_CREDIT_NOTE
    assert (by_id[beyond.state.id].kind, by_id[beyond.state.id].status) == (DIFFERENCE, PENDING)
    assert {change.event for change in changes} == {EVENT_RECLASSIFIED}
    assert all(change.line is None and not change.voided for change in changes)


async def test_the_threshold_defaults_to_one_percent_and_a_change_reclassifies() -> None:
    repository = FakeNoveltyRepository()
    small = await repository.create(
        line("small", price="50400", quotation="50000"), DIFFERENCE, PENDING, None, NOW
    )
    big = await repository.create(
        line("big", price="52500", quotation="50000"), DIFFERENCE, PENDING, None, NOW
    )
    store = FakeSettingsStore()
    service = settings(repository, store=store)

    assert await service.novelty_threshold() == D("0.01")
    overview = await service.overview(PERSON)
    assert overview.parameters[0].is_default and overview.general_increment == D("0.004")
    # 0,8 % is within the default ±1 %: the next reclassification resolves it.
    assert await service.reclassify() == 1
    assert repository.rows[small]["status"] == RESOLVED
    assert repository.rows[big]["status"] == PENDING

    update = await service.set_parameters(PERSON, {NOVELTY_THRESHOLD: "0,06"}, note="Área")

    assert update.reclassified == 1 and repository.rows[big]["status"] == RESOLVED
    assert await service.novelty_threshold() == D("0.06")
    assert update.overview.changes[0].entity == COSTS_PARAMETER
    assert update.overview.changes[0].note == "Área"
    assert not update.overview.parameters[0].is_default

    back = await service.set_parameters(PERSON, {NOVELTY_THRESHOLD: "0.001"})
    assert back.reclassified == 2
    assert {row["status"] for row in repository.rows.values()} == {PENDING}


async def test_who_changes_the_settings_and_what_is_refused() -> None:
    with pytest.raises(ForbiddenError):
        await settings(manage=False, read=False).overview(PERSON)
    reader = settings(manage=False)
    assert (await reader.overview(PERSON)).can_manage is False
    with pytest.raises(ForbiddenError):
        await reader.set_parameters(PERSON, {NOVELTY_THRESHOLD: "0.02"})
    service = settings()
    for values in ({}, {"otro": "1"}, {NOVELTY_THRESHOLD: "x"}, {NOVELTY_THRESHOLD: "0.2"}):
        with pytest.raises(InvalidInputError):
            await service.set_parameters(PERSON, values)
    with pytest.raises(InvalidInputError, match="mismos"):
        await service.set_parameters(PERSON, {NOVELTY_THRESHOLD: "0.01"})


async def test_the_job_reclassifies_the_kept_novelties_beyond_its_window() -> None:
    repository = FakeNoveltyRepository()
    # Kept with the old 0,1 % and older than the 45 days the job re-reads.
    old = await repository.create(
        line("old", day=date(2026, 9, 1), price="50250", quotation="50000"),
        DIFFERENCE,
        PENDING,
        None,
        NOW,
    )
    service = NoveltyService(
        repository,
        FakeSource(line("up", price="52500", quotation="50000")),
        access(),
        FakeStorage(),
        FakeGuard(),
        threshold=settings(repository),
        sync_days=45,
        start_date=date(2026, 9, 1),
        today=lambda: TODAY,
        clock=lambda: NOW,
    )

    report = await service.sync()

    assert report["reclassified"] == 1 and report["created"] == 1
    assert repository.rows[old]["kind"] == NO_LONGER
    assert repository.rows[old]["status"] == RESOLVED
