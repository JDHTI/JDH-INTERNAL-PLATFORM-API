"""Actualización de maestros (2026-12-07): launch, follow, notify, Productos waits for Clientes."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
)
from app.modules.identity.domain.principal import Principal
from app.modules.masters_refresh.application.service import IN_COURSE, MasterRefreshService
from app.modules.masters_refresh.domain.entities import (
    DwhState,
    LaunchResult,
    MasterRefresh,
    RefreshStatus,
    SequenceStatus,
    scheduled_load_warning,
)

NOON = datetime(2026, 12, 7, 17, 0, tzinfo=UTC)  # 12:00 in Bogotá: no scheduled load
CLIENTES_SEQ = "clientes_vendedor"
PRODUCTOS_SEQ = "productos_maestro"


class Clock:
    def __init__(self) -> None:
        self.now = NOON

    def __call__(self) -> datetime:
        return self.now


class FakeRepository:
    def __init__(self) -> None:
        self.rows: dict = {}

    async def add(self, refresh: MasterRefresh) -> MasterRefresh:
        if any(r.master == refresh.master and r.is_open for r in self.rows.values()):
            raise ConflictError("open")
        self.rows[refresh.id] = refresh
        return refresh

    async def save(self, refresh: MasterRefresh) -> MasterRefresh:
        self.rows[refresh.id] = refresh
        return refresh

    async def open(self) -> list[MasterRefresh]:
        return sorted((r for r in self.rows.values() if r.is_open), key=lambda r: r.requested_at)

    async def history(self, limit: int) -> list[MasterRefresh]:
        return sorted(self.rows.values(), key=lambda r: r.requested_at, reverse=True)[:limit]

    async def last_success(self, master: str) -> MasterRefresh | None:
        done = [
            r
            for r in self.rows.values()
            if r.master == master and r.status is RefreshStatus.EXITOSA
        ]
        return max(done, key=lambda r: r.requested_at, default=None)


class FakeDwh:
    """dwh-api with the DWH's rule: Productos is refused while Clientes runs."""

    configured = True

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.states = {
            CLIENTES_SEQ: SequenceStatus(DwhState.INACTIVA),
            PRODUCTOS_SEQ: SequenceStatus(DwhState.INACTIVA),
        }
        self.launched: list[str] = []
        self.down = False

    async def launch(self, sequence: str) -> LaunchResult:
        if self.down:
            raise DependencyUnavailableError("down")
        if self.states[sequence].busy:
            return LaunchResult(accepted=False, en_curso=(sequence,))
        if sequence == PRODUCTOS_SEQ and self.states[CLIENTES_SEQ].busy:
            return LaunchResult(accepted=False, en_curso=(CLIENTES_SEQ,))
        at = self.clock().replace(microsecond=0)
        self.states[sequence] = SequenceStatus(DwhState.EN_COLA, solicitada_at=at)
        self.launched.append(sequence)
        return LaunchResult(accepted=True, solicitada_at=at)

    async def state(self, sequence: str) -> SequenceStatus:
        if self.down:
            raise DependencyUnavailableError("down")
        return self.states[sequence]

    def finish(self, sequence: str, estado: DwhState = DwhState.EXITOSA) -> None:
        current = self.states[sequence]
        self.states[sequence] = replace(
            current,
            estado=estado,
            corrida_id="c-1",
            inicio=current.solicitada_at,
            datos_listos=self.clock() if estado is DwhState.EXITOSA else None,
            fin=self.clock(),
            duracion_s=330,
            codigo_salida=0 if estado is DwhState.EXITOSA else 1,
        )


class FakeBell:
    def __init__(self) -> None:
        self.rung: list[tuple] = []

    async def ring(self, user_ids, key, title, summary, path) -> None:
        self.rung.append((user_ids, key, title, summary, path))


class FakeFollowUp:
    def __init__(self) -> None:
        self.queued: list[tuple[str, str]] = []

    async def queue(self, job: str, triggered_by: str) -> bool:
        self.queued.append((job, triggered_by))
        return True


class Policy:
    def __init__(self, manage: bool = True, read: bool = True) -> None:
        self.manage, self.read = manage, read

    async def is_manager(self, principal) -> bool:
        return self.manage

    async def can_read(self, principal) -> bool:
        return self.read


def person() -> Principal:
    return Principal(
        user_id=uuid4(), email="bi@jdh.com.co", display_name="BI", is_platform_admin=False
    )


@pytest.fixture
def world():
    clock = Clock()
    repo, dwh, bell, follow = FakeRepository(), FakeDwh(clock), FakeBell(), FakeFollowUp()
    service = MasterRefreshService(repo, dwh, Policy(), bell=bell, follow_up=follow, clock=clock)
    return service, repo, dwh, bell, follow, clock


async def test_a_refresh_is_followed_until_the_dwh_has_the_data(world) -> None:
    service, repo, dwh, bell, follow, clock = world
    who = person()

    result = await service.request(who, ["productos"])

    [outcome] = result.outcomes
    assert outcome.message is None and outcome.refresh.status is RefreshStatus.EN_COLA
    assert dwh.launched == [PRODUCTOS_SEQ] and result.warning is None
    # Running: the platform follows it; nothing is said yet.
    dwh.states[PRODUCTOS_SEQ] = replace(dwh.states[PRODUCTOS_SEQ], estado=DwhState.CORRIENDO)
    assert await service.advance() == 1
    assert (await repo.open())[0].status is RefreshStatus.CORRIENDO and not bell.rung
    clock.now += timedelta(minutes=6)
    dwh.finish(PRODUCTOS_SEQ)

    await service.advance()

    done = repo.rows[outcome.refresh.id]
    assert done.status is RefreshStatus.EXITOSA and done.duration_s == 330
    assert done.data_ready_at == clock.now
    assert done.follow_up_jobs == ("masters-warm-products", "commercial-sync-products")
    assert [job for job, _ in follow.queued] == list(done.follow_up_jobs)
    [(users, _, title, summary, path)] = bell.rung
    assert users == [who.user_id] and "lista" in title
    assert "12:06" in summary and path == "/bi/actualizacion-maestros"


async def test_an_older_run_of_the_dwh_is_not_taken_for_the_new_one(world) -> None:
    service, repo, dwh, bell, _, clock = world
    earlier = clock.now - timedelta(hours=2)
    dwh.states[PRODUCTOS_SEQ] = SequenceStatus(DwhState.EXITOSA, solicitada_at=earlier)
    await service.request(person(), ["productos"])
    # The launch is still registering in systemd: /estado shows the morning's run.
    dwh.states[PRODUCTOS_SEQ] = SequenceStatus(DwhState.EXITOSA, solicitada_at=earlier)

    await service.advance()

    assert (await repo.open())[0].status is RefreshStatus.EN_COLA and not bell.rung


async def test_productos_waits_for_clientes_asked_together(world) -> None:
    service, repo, dwh, _, follow, _ = world

    result = await service.request(person(), ["productos", "clientes"])

    clientes, productos = result.outcomes
    assert (clientes.master, productos.master) == ("clientes", "productos")
    assert productos.refresh.status is RefreshStatus.ESPERANDO
    assert productos.message == "Se lanzará cuando termine Clientes"
    assert dwh.launched == [CLIENTES_SEQ]
    await service.advance()
    assert dwh.launched == [CLIENTES_SEQ]  # Clientes still in course

    dwh.finish(CLIENTES_SEQ)
    await service.advance()

    assert dwh.launched == [CLIENTES_SEQ, PRODUCTOS_SEQ]
    assert repo.rows[productos.refresh.id].status is RefreshStatus.EN_COLA
    assert ("masters-warm-identity", "actualizacion-maestros:bi@jdh.com.co") in follow.queued


async def test_a_409_for_another_sequence_waits_and_launches_again(world) -> None:
    service, repo, dwh, _, _, clock = world
    # Clientes launched by someone else straight in the DWH.
    dwh.states[CLIENTES_SEQ] = SequenceStatus(DwhState.CORRIENDO, solicitada_at=clock.now)

    [outcome] = (await service.request(person(), ["productos"])).outcomes

    assert outcome.refresh.status is RefreshStatus.ESPERANDO and outcome.refresh.launched_at is None
    assert outcome.message == "Se lanzará cuando termine Clientes" and dwh.launched == []
    dwh.finish(CLIENTES_SEQ)
    await service.advance()
    assert repo.rows[outcome.refresh.id].status is RefreshStatus.EN_COLA
    assert dwh.launched == [PRODUCTOS_SEQ]


async def test_a_409_for_the_same_sequence_follows_the_run_in_course(world) -> None:
    service, repo, dwh, bell, _, clock = world
    started = clock.now - timedelta(minutes=3)
    dwh.states[CLIENTES_SEQ] = SequenceStatus(
        DwhState.CORRIENDO, solicitada_at=started, inicio=started
    )

    [outcome] = (await service.request(person(), ["clientes"])).outcomes

    assert outcome.message == IN_COURSE and outcome.refresh.joined
    assert outcome.refresh.status is RefreshStatus.CORRIENDO and dwh.launched == []
    dwh.finish(CLIENTES_SEQ, DwhState.FALLIDA)
    await service.advance()
    failed = repo.rows[outcome.refresh.id]
    assert failed.status is RefreshStatus.FALLIDA and "Teams" in failed.error
    assert "falló" in bell.rung[0][2]


async def test_a_master_in_course_is_not_launched_twice(world) -> None:
    service, _, dwh, _, _, _ = world
    await service.request(person(), ["clientes"])

    [outcome] = (await service.request(person(), ["clientes"])).outcomes

    assert outcome.message == IN_COURSE and dwh.launched == [CLIENTES_SEQ]


async def test_three_hours_without_an_answer_count_as_failed(world) -> None:
    service, repo, dwh, bell, follow, clock = world
    [outcome] = (await service.request(person(), ["clientes"])).outcomes
    dwh.down = True
    await service.advance()
    assert repo.rows[outcome.refresh.id].is_open

    clock.now += timedelta(hours=3, minutes=1)
    await service.advance()

    expired = repo.rows[outcome.refresh.id]
    assert expired.status is RefreshStatus.FALLIDA and "3 horas" in expired.error
    assert len(bell.rung) == 1 and not follow.queued


async def test_the_request_checks_access_input_and_the_dwh(world) -> None:
    service, repo, dwh, _, _, clock = world
    with pytest.raises(InvalidInputError, match="desconocido"):
        await service.request(person(), ["proveedores"])
    service.policy = Policy(manage=False)
    with pytest.raises(ForbiddenError):
        await service.request(person(), ["clientes"])
    service.policy = Policy()
    service.enabled = False
    with pytest.raises(ConflictError, match="apagada"):
        await service.request(person(), ["clientes"])
    service.enabled = True
    dwh.down = True
    with pytest.raises(DependencyUnavailableError):
        await service.request(person(), ["clientes"])
    # Recorded as failed (the audit), without a notice: the person saw the error.
    [failed] = repo.rows.values()
    assert failed.status is RefreshStatus.FALLIDA and failed.notified_at is None


async def test_the_overview_shows_each_master_and_survives_the_dwh(world) -> None:
    service, _, dwh, _, _, clock = world
    await service.request(person(), ["clientes", "productos"])

    overview = await service.overview(person())

    clientes, productos = overview.masters
    assert clientes.current.status is RefreshStatus.EN_COLA and clientes.dwh.busy
    assert productos.waits_for == "clientes" and productos.current.status is RefreshStatus.ESPERANDO
    assert len(overview.history) == 2
    dwh.down = True
    again = await service.overview(person())
    assert again.masters[0].dwh is None and "contactar" in again.masters[0].dwh_error
    service.policy = Policy(manage=False, read=False)
    with pytest.raises(ForbiddenError):
        await service.overview(person())


def test_the_scheduled_loads_warn() -> None:
    bogota = datetime(2026, 12, 7, 8, 0)
    assert scheduled_load_warning(bogota) is not None
    assert scheduled_load_warning(bogota.replace(hour=13, minute=40)) is not None
    assert scheduled_load_warning(bogota.replace(hour=11, minute=0)) is None
    assert scheduled_load_warning(bogota.replace(hour=16, minute=10)) is None
