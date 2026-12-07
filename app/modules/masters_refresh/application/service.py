"""Actualización de maestros (Maestros generales, 2026-12-07).

- ``read`` on ``actualizacion-maestros`` sees the panel; ``manage`` launches a refresh. On by
  default in BI; an administrator switches it on in other areas.
- A refresh is manual only: no schedule. The platform asks ``dwh-api`` to launch the master's
  sequence, and the background loop (:meth:`MasterRefreshService.advance`) follows it every
  30-60 s until the DWH reports it done, three hours at most.
- When it ends, whoever launched it gets a notice in their bell: with the time the data was
  ready, or that it failed (the DWH posts the detail in its Teams channel). A success also
  queues the platform's own copies of that master (``follow_up_jobs``).
- Productos waits in the platform while Clientes is queued or running (the DWH would skip it);
  asked together, Clientes goes first.
- Every refresh is recorded (who, what and when): the DWH only sees a call with the API key.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from app.modules.identity.domain.principal import Principal
from app.modules.masters_refresh.domain.entities import (
    MASTERS,
    MASTERS_BY_KEY,
    WAITS_FOR,
    DwhState,
    MasterRefresh,
    RefreshableMaster,
    RefreshStatus,
    SequenceStatus,
    follows,
    scheduled_load_warning,
)
from app.modules.masters_refresh.domain.ports import (
    Bell,
    FollowUp,
    Policy,
    RefreshRepository,
    SequenceLauncher,
)

logger = logging.getLogger(__name__)
BOGOTA = ZoneInfo("America/Bogota")
IN_COURSE = "Ya hay una actualización en curso"
UNREACHABLE = "No fue posible contactar al DWH; intenta de nuevo en unos minutos"
_DWH_STATUS = {
    DwhState.EN_COLA: RefreshStatus.EN_COLA,
    DwhState.CORRIENDO: RefreshStatus.CORRIENDO,
    DwhState.EXITOSA: RefreshStatus.EXITOSA,
    DwhState.FALLIDA: RefreshStatus.FALLIDA,
}


@dataclass(frozen=True)
class MasterCard:
    """A master in the panel: its refresh in course, its last one and the DWH's state."""

    master: RefreshableMaster
    current: MasterRefresh | None
    last: MasterRefresh | None
    last_success: MasterRefresh | None
    dwh: SequenceStatus | None
    dwh_error: str | None
    # Another master it waits for while that one is in course (Productos for Clientes).
    waits_for: str | None


@dataclass(frozen=True)
class Overview:
    configured: bool
    enabled: bool
    warning: str | None
    masters: list[MasterCard]
    history: list[MasterRefresh]


@dataclass(frozen=True)
class Outcome:
    """What happened to one master of a request."""

    master: str
    refresh: MasterRefresh | None
    # Shown as information, not as an error (a refresh already in course, a joined run).
    message: str | None = None


@dataclass(frozen=True)
class RequestResult:
    outcomes: list[Outcome]
    warning: str | None


class MasterRefreshService:
    """Launch a master's DWH sequence, follow it and tell whoever launched it."""

    def __init__(
        self,
        repository: RefreshRepository,
        launcher: SequenceLauncher,
        policy: Policy,
        bell: Bell | None = None,
        follow_up: FollowUp | None = None,
        enabled: bool = True,
        max_hours: float = 3.0,
        area_slug: str = "bi",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (RefreshRepository): The refreshes (the audit).
            launcher (SequenceLauncher): ``dwh-api``.
            policy (Policy): Who reads and manages ``actualizacion-maestros``.
            bell (Bell | None): Notifies whoever launched a refresh when it ends.
            follow_up (FollowUp | None): Queues the platform's copies after a success.
            enabled (bool): Whether the background loop that follows the refreshes runs.
            max_hours (float): Longest a refresh is followed before it counts as failed.
            area_slug (str): Area of the panel, for the link of the notice.
            clock (Callable[[], datetime] | None): Current instant (tests).
        """

        self.repository = repository
        self.launcher = launcher
        self.policy = policy
        self.bell = bell
        self.follow_up = follow_up
        self.enabled = enabled
        self.max_age = timedelta(hours=max_hours)
        self.area_slug = (area_slug or "bi").strip() or "bi"
        self.clock = clock or (lambda: datetime.now(UTC))

    # --- Access ---

    async def permissions(self, principal: Principal) -> tuple[bool, bool]:
        """``(can_read, can_manage)``; never raises."""

        manage = await self.policy.is_manager(principal)
        return manage or await self.policy.can_read(principal), manage

    async def _require_read(self, principal: Principal) -> None:
        if not any(await self.permissions(principal)):
            raise ForbiddenError("No tienes permiso para consultar la actualización de maestros")

    # --- The panel ---

    async def overview(self, principal: Principal, history: int = 20) -> Overview:
        """Each master with its refresh in course, its last ones and the DWH's state.

        The DWH is asked live; when it cannot be reached a card carries ``dwh_error`` and the
        rest still answers.
        """

        await self._require_read(principal)
        open_by_master = {item.master: item for item in await self.repository.open()}
        recent = await self.repository.history(max(1, min(history, 100)))
        cards: list[MasterCard] = []
        for master in MASTERS:
            dwh, error = await self._dwh_state(master)
            last = next((item for item in recent if item.master == master.key), None)
            waits_for = next(
                (other for other in WAITS_FOR.get(master.key, ()) if other in open_by_master),
                None,
            )
            cards.append(
                MasterCard(
                    master=master,
                    current=open_by_master.get(master.key),
                    last=last,
                    last_success=await self.repository.last_success(master.key),
                    dwh=dwh,
                    dwh_error=error,
                    waits_for=waits_for,
                )
            )
        return Overview(
            configured=self.launcher.configured,
            enabled=self.enabled,
            warning=self.warning(),
            masters=cards,
            history=recent,
        )

    def warning(self) -> str | None:
        """The warning when a launch now would wait behind a scheduled DWH load."""

        return scheduled_load_warning(self.clock().astimezone(BOGOTA))

    async def _dwh_state(
        self, master: RefreshableMaster
    ) -> tuple[SequenceStatus | None, str | None]:
        if not self.launcher.configured:
            return None, "El enlace con el DWH no está configurado"
        try:
            return await self.launcher.state(master.sequence), None
        except NotFoundError:
            return None, f"El DWH todavía no ofrece la secuencia {master.sequence}"
        except DependencyUnavailableError:
            return None, UNREACHABLE

    # --- Launching ---

    async def request(self, principal: Principal, masters: Iterable[str]) -> RequestResult:
        """Launch the refresh of these masters (Clientes before Productos).

        A master with a refresh in course is not launched again ("ya hay una actualización en
        curso", not an error). Productos asked while Clientes is in course waits in the
        platform and is launched when Clientes ends.

        Raises:
            ForbiddenError: Without ``manage``.
            InvalidInputError: No master, or one the panel does not offer.
            ConflictError: The background loop is off.
            DependencyUnavailableError: The DWH link is not configured, or no master could be
                launched because the DWH cannot be reached.
        """

        if not await self.policy.is_manager(principal):
            raise ForbiddenError("No tienes permiso para actualizar los maestros")
        asked = {str(key).strip().lower() for key in masters if key and str(key).strip()}
        unknown = sorted(asked - MASTERS_BY_KEY.keys())
        if unknown:
            raise InvalidInputError(f"Maestro desconocido: {', '.join(unknown)}")
        if not asked:
            raise InvalidInputError("Elige qué maestros quieres actualizar")
        if not self.enabled:
            raise ConflictError(
                "La actualización de maestros está apagada (MASTERS_REFRESH_ENABLED)"
            )
        if not self.launcher.configured:
            raise DependencyUnavailableError("El enlace con el DWH no está configurado")
        open_by_master = {item.master: item for item in await self.repository.open()}
        outcomes: list[Outcome] = []
        for master in (item for item in MASTERS if item.key in asked):
            if master.key in open_by_master:
                outcomes.append(Outcome(master.key, open_by_master[master.key], IN_COURSE))
                continue
            waits = self._must_wait(master, set(open_by_master))
            refresh = MasterRefresh(
                id=uuid.uuid4(),
                master=master.key,
                sequence=master.sequence,
                status=RefreshStatus.ESPERANDO if waits else RefreshStatus.EN_COLA,
                requested_by=principal.email,
                requested_by_id=principal.user_id,
                requested_at=self.clock(),
            )
            try:
                refresh = await self.repository.add(refresh)
            except ConflictError:
                outcomes.append(Outcome(master.key, None, IN_COURSE))
                continue
            if waits:
                message = f"Se lanzará cuando termine {_label(WAITS_FOR[master.key][0])}"
                outcomes.append(Outcome(master.key, refresh, message))
            else:
                refresh, message = await self._launch(refresh, notify=False)
                outcomes.append(Outcome(master.key, refresh, message))
            if refresh.is_open:
                open_by_master[master.key] = refresh
        launched = [item for item in outcomes if item.refresh is not None and item.refresh.is_open]
        if not launched and all(item.message == UNREACHABLE for item in outcomes):
            raise DependencyUnavailableError(UNREACHABLE)
        return RequestResult(outcomes, self.warning())

    @staticmethod
    def _must_wait(master: RefreshableMaster, open_masters: set[str]) -> bool:
        """Whether a master it waits for has a refresh in course in the platform. One the
        DWH runs on its own is caught by its 409 (``en_curso``) at launch."""

        return any(other in open_masters for other in WAITS_FOR.get(master.key, ()))

    async def _launch(
        self, refresh: MasterRefresh, notify: bool
    ) -> tuple[MasterRefresh, str | None]:
        """Ask the DWH to launch the refresh's sequence.

        A 409 for the same sequence: the refresh follows the run in course. A 409 for another
        one (its dbt turn would be skipped): the refresh waits and the loop launches it again
        when that one ends.
        """

        now = self.clock()
        try:
            result = await self.launcher.launch(refresh.sequence)
            if result.accepted:
                refresh = replace(
                    refresh,
                    status=RefreshStatus.EN_COLA,
                    launched_at=now,
                    dwh_requested_at=result.solicitada_at or now,
                )
                return await self.repository.save(refresh), None
            if result.blocked_by_other(refresh.sequence):
                if refresh.status is not RefreshStatus.ESPERANDO:
                    refresh = await self.repository.save(
                        replace(refresh, status=RefreshStatus.ESPERANDO)
                    )
                names = ", ".join(_sequence_label(item) for item in result.en_curso)
                return refresh, f"Se lanzará cuando termine {names}"
            state = await self.launcher.state(refresh.sequence)
        except NotFoundError:
            failed = await self._finish(
                refresh,
                RefreshStatus.FALLIDA,
                error=f"El DWH no ofrece la secuencia {refresh.sequence}",
                notify=notify,
            )
            return failed, failed.error
        except DependencyUnavailableError:
            failed = await self._finish(
                refresh, RefreshStatus.FALLIDA, error=UNREACHABLE, notify=notify
            )
            return failed, UNREACHABLE
        # 409: the DWH already has it queued or running; this refresh follows that run.
        refresh = replace(
            refresh,
            status=_DWH_STATUS.get(state.estado, RefreshStatus.EN_COLA)
            if state.busy
            else RefreshStatus.EN_COLA,
            launched_at=now,
            joined=True,
            dwh_requested_at=state.solicitada_at or now,
            corrida_id=state.corrida_id,
            started_at=state.inicio,
        )
        return await self.repository.save(refresh), IN_COURSE

    # --- Following (the background loop) ---

    async def advance(self) -> int:
        """Move every open refresh forward: launch the waiting ones that may go, read the DWH
        for the launched ones, close the finished ones (and the ones past ``max_hours``).

        Returns:
            int: How many refreshes changed.
        """

        changed = 0
        for refresh in await self.repository.open():
            try:
                updated = await self._advance(refresh)
            except DependencyUnavailableError:
                logger.info("masters refresh: the DWH did not answer for %s", refresh.master)
                updated = await self._expire(refresh)
            except Exception:
                logger.exception("masters refresh: %s could not move forward", refresh.id)
                continue
            if updated != refresh:
                changed += 1
        return changed

    async def _expire(self, refresh: MasterRefresh) -> MasterRefresh:
        if self.clock() - refresh.requested_at < self.max_age:
            return refresh
        hours = self.max_age.total_seconds() / 3600
        return await self._finish(
            refresh,
            RefreshStatus.FALLIDA,
            error=f"El DWH no terminó la actualización en {hours:g} horas",
        )

    async def _advance(self, refresh: MasterRefresh) -> MasterRefresh:
        expired = await self._expire(refresh)
        if not expired.is_open:
            return expired
        if refresh.status is RefreshStatus.ESPERANDO:
            others = {item.master for item in await self.repository.open() if item.id != refresh.id}
            master = MASTERS_BY_KEY.get(refresh.master)
            if master is None or self._must_wait(master, others):
                return refresh
            launched, _ = await self._launch(refresh, notify=True)
            return launched
        state = await self.launcher.state(refresh.sequence)
        if not follows(state, refresh):
            return refresh
        status = _DWH_STATUS.get(state.estado)
        if status is None:
            return refresh
        updated = replace(
            refresh,
            corrida_id=state.corrida_id or refresh.corrida_id,
            started_at=state.inicio or refresh.started_at,
            data_ready_at=state.datos_listos or refresh.data_ready_at,
            duration_s=state.duracion_s if state.duracion_s is not None else refresh.duration_s,
            exit_code=state.codigo_salida,
        )
        if status in (RefreshStatus.EXITOSA, RefreshStatus.FALLIDA):
            error = None
            if status is RefreshStatus.FALLIDA:
                error = "El DWH reportó la actualización fallida"
                if state.codigo_salida is not None:
                    error += f" (código {state.codigo_salida})"
                error += ". El detalle quedó en el canal de Teams del DWH"
            return await self._finish(updated, status, error=error, finished_at=state.fin)
        updated = replace(updated, status=status)
        if updated == refresh:
            return refresh
        return await self.repository.save(updated)

    async def _finish(
        self,
        refresh: MasterRefresh,
        status: RefreshStatus,
        *,
        error: str | None = None,
        finished_at: datetime | None = None,
        notify: bool = True,
    ) -> MasterRefresh:
        now = self.clock()
        follow_up: tuple[str, ...] = ()
        if status is RefreshStatus.EXITOSA:
            follow_up = await self._follow_up(refresh)
        done = replace(
            refresh,
            status=status,
            error=error,
            finished_at=finished_at or now,
            follow_up_jobs=follow_up,
            notified_at=now if notify and self.bell is not None else None,
        )
        done = await self.repository.save(done)
        if notify:
            await self._notify(done)
        return done

    async def _follow_up(self, refresh: MasterRefresh) -> tuple[str, ...]:
        master = MASTERS_BY_KEY.get(refresh.master)
        if self.follow_up is None or master is None:
            return ()
        queued: list[str] = []
        for job in master.follow_up_jobs:
            try:
                if await self.follow_up.queue(
                    job, f"actualizacion-maestros:{refresh.requested_by}"
                ):
                    queued.append(job)
            except Exception:
                logger.warning("masters refresh: job %s could not be queued", job, exc_info=True)
        return tuple(queued)

    async def _notify(self, refresh: MasterRefresh) -> None:
        if self.bell is None or refresh.requested_by_id is None:
            return
        label = _label(refresh.master)
        if refresh.status is RefreshStatus.EXITOSA:
            ready = refresh.data_ready_at or refresh.finished_at
            at = ready.astimezone(BOGOTA).strftime("%H:%M") if ready else None
            title = f"{label}: actualización lista"
            summary = (
                f"Los datos de {label} quedaron listos en el DWH"
                + (f" a las {at}" if at else "")
                + "."
            )
            if refresh.follow_up_jobs:
                summary += " La plataforma copia los suyos en unos minutos."
        else:
            title = f"{label}: la actualización falló"
            summary = (refresh.error or "El DWH no pudo actualizar el maestro") + "."
        try:
            await self.bell.ring(
                [refresh.requested_by_id],
                f"masters-refresh:{refresh.id}:{refresh.status.value}",
                title,
                summary,
                f"/{self.area_slug}/actualizacion-maestros",
            )
        except Exception:
            logger.warning(
                "masters refresh: the notice of %s was not sent", refresh.id, exc_info=True
            )


def _label(master: str) -> str:
    found = MASTERS_BY_KEY.get(master)
    return found.label if found else master


def _sequence_label(sequence: str) -> str:
    return next((item.label for item in MASTERS if item.sequence == sequence), sequence)


__all__ = [
    "IN_COURSE",
    "UNREACHABLE",
    "MasterCard",
    "MasterRefreshService",
    "Outcome",
    "Overview",
    "RequestResult",
]
