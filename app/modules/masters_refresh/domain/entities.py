"""The masters a person refreshes on demand in the DWH, and the rules of a refresh.

Each master is a DWH sequence (``clientes_vendedor``, ``productos_maestro``) that reloads it
from the ERP and re-publishes its ``consumo`` views atomically: while it runs, the views keep
serving the previous data. The DWH launches a sequence through ``dwh-api``
(``POST /secuencias/{nombre}/lanzar``) and reports it on ``GET /secuencias/{nombre}/estado``.

Clientes and Productos share one dbt turn in the DWH: Productos launched while Clientes is
queued or running would end without refreshing anything, so the DWH refuses it (409 with
``en_curso: ["clientes_vendedor"]``), while Clientes simply waits for Productos. So Productos
waits in the platform (``esperando``) until Clientes is done, and is launched then.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from enum import StrEnum
from uuid import UUID

# The permission key (catalog ``app/modules/areas``): ``read`` sees the panel, ``manage``
# launches a refresh.
MODULE = "actualizacion-maestros"
CLIENTES = "clientes"
PRODUCTOS = "productos"


@dataclass(frozen=True)
class RefreshableMaster:
    """A master the panel offers, with the DWH sequence that refreshes it."""

    key: str
    label: str
    description: str
    sequence: str
    # Typical minutes the DWH takes (measured by the DWH team, 2026-12-07).
    typical_minutes: int
    # Platform jobs (``app/modules/jobs``) that copy this master from ``consumo``: queued when
    # the DWH has the fresh data, so the platform does not keep the morning's copy.
    follow_up_jobs: tuple[str, ...] = ()


MASTERS: tuple[RefreshableMaster, ...] = (
    RefreshableMaster(
        CLIENTES,
        "Clientes",
        "Terceros, clientes, contactos y criterios del ERP; reconstruye las vistas de clientes "
        "(consumo.clientes, clientes_cartera y demás)",
        "clientes_vendedor",
        15,
        ("masters-warm-identity", "commercial-sync-identity"),
    ),
    RefreshableMaster(
        PRODUCTOS,
        "Productos",
        "Maestro de productos del ERP y sus 15 vistas (consumo.productos, ventas, "
        "inventario_fecha, entradas_compras y demás); no trae precios de lista",
        "productos_maestro",
        6,
        ("masters-warm-products", "commercial-sync-products"),
    ),
)
MASTERS_BY_KEY = {master.key: master for master in MASTERS}
# Productos waits for these: launched while one of them runs, the DWH would skip it.
WAITS_FOR: dict[str, tuple[str, ...]] = {PRODUCTOS: (CLIENTES,)}


class RefreshStatus(StrEnum):
    """Where a refresh is, in the platform."""

    # Not launched yet: it waits for another master (Productos waits for Clientes).
    ESPERANDO = "esperando"
    # Launched; the DWH has it waiting for another sequence of its own.
    EN_COLA = "en_cola"
    CORRIENDO = "corriendo"
    EXITOSA = "exitosa"
    FALLIDA = "fallida"


OPEN_STATUSES = (RefreshStatus.ESPERANDO, RefreshStatus.EN_COLA, RefreshStatus.CORRIENDO)


class DwhState(StrEnum):
    """``estado`` of ``GET /secuencias/{nombre}/estado``."""

    INACTIVA = "inactiva"
    EN_COLA = "en_cola"
    CORRIENDO = "corriendo"
    EXITOSA = "exitosa"
    FALLIDA = "fallida"


BUSY_DWH_STATES = (DwhState.EN_COLA, DwhState.CORRIENDO)


@dataclass(frozen=True)
class SequenceStatus:
    """A DWH sequence as ``dwh-api`` reports it (its last run, or the one in course)."""

    estado: DwhState
    descripcion: str | None = None
    # extraccion | transformacion | publicacion | cierre, only while it runs.
    fase: str | None = None
    detalle: str | None = None
    corrida_id: str | None = None
    solicitada_at: datetime | None = None
    inicio: datetime | None = None
    # When the fresh data became visible in ``consumo``.
    datos_listos: datetime | None = None
    fin: datetime | None = None
    duracion_s: int | None = None
    codigo_salida: int | None = None
    ultima_actualizacion_exitosa: datetime | None = None
    duracion_tipica_s: int | None = None

    @property
    def busy(self) -> bool:
        return self.estado in BUSY_DWH_STATES


@dataclass(frozen=True)
class LaunchResult:
    """What ``POST /secuencias/{nombre}/lanzar`` answered."""

    # ``False``: 409, refused because of the sequences in ``en_curso``.
    accepted: bool
    solicitada_at: datetime | None = None
    # The 409's ``detail.en_curso``: the same sequence (already queued or running: follow that
    # run) or another one (the DWH refused it because its dbt turn would be skipped: launch it
    # again when that one ends).
    en_curso: tuple[str, ...] = ()

    def blocked_by_other(self, sequence: str) -> bool:
        """Whether the refusal is for another sequence in course, not this one."""

        return not self.accepted and bool(self.en_curso) and sequence not in self.en_curso


@dataclass(frozen=True)
class MasterRefresh:
    """One refresh a person asked for (the platform's audit: the DWH sees only an API key)."""

    id: UUID
    master: str
    sequence: str
    status: RefreshStatus
    requested_by: str
    requested_by_id: UUID | None
    requested_at: datetime
    launched_at: datetime | None = None
    # ``solicitada_at`` of the DWH run this refresh follows (its own launch, or the run already
    # in course when the DWH answered 409).
    dwh_requested_at: datetime | None = None
    # The DWH was already running it when asked (409): the refresh follows that run.
    joined: bool = False
    corrida_id: str | None = None
    started_at: datetime | None = None
    data_ready_at: datetime | None = None
    finished_at: datetime | None = None
    duration_s: int | None = None
    exit_code: int | None = None
    error: str | None = None
    follow_up_jobs: tuple[str, ...] = field(default_factory=tuple)
    notified_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


# A run whose ``solicitada_at`` is up to this much earlier still counts as ours (clocks).
_REQUEST_SKEW = timedelta(seconds=5)
# Without ``solicitada_at``: a run that started up to this much before the launch is ours.
_START_SKEW = timedelta(minutes=2)


def follows(state: SequenceStatus, refresh: MasterRefresh) -> bool:
    """Whether the DWH's last run is the one the refresh launched (or joined), not an older one.

    Args:
        state (SequenceStatus): The sequence as the DWH reports it now.
        refresh (MasterRefresh): A launched refresh.

    Returns:
        bool: ``True`` when the state speaks of the refresh's run.
    """

    if refresh.dwh_requested_at is not None and state.solicitada_at is not None:
        return state.solicitada_at >= refresh.dwh_requested_at - _REQUEST_SKEW
    if refresh.launched_at is not None and state.inicio is not None:
        return state.inicio >= refresh.launched_at - _START_SKEW
    return False


# The DWH's own scheduled sequences (Bogotá): a manual run launched then waits in its queue
# (up to 2 h 30 when it falls on a long one). The panel warns; it does not block.
SCHEDULED_WINDOWS: tuple[tuple[time, time], ...] = (
    (time(6, 35), time(7, 5)),
    (time(7, 30), time(9, 30)),
    (time(9, 35), time(10, 5)),
    (time(13, 35), time(14, 5)),
    (time(15, 35), time(16, 5)),
)
SCHEDULED_WARNING = (
    "A esta hora corren las cargas programadas del DWH (06:35, 07:30 a 09:30, 09:35, 13:35 y "
    "15:35): la actualización puede quedar en cola hasta que terminen."
)


def scheduled_load_warning(local: datetime) -> str | None:
    """The warning to show when a launch now would wait behind a scheduled DWH load.

    Args:
        local (datetime): The current time in Bogotá.

    Returns:
        str | None: The warning, or ``None`` outside the scheduled windows.
    """

    now = local.time()
    for start, end in SCHEDULED_WINDOWS:
        if start <= now < end:
            return SCHEDULED_WARNING
    return None


__all__ = [
    "BUSY_DWH_STATES",
    "CLIENTES",
    "MASTERS",
    "MASTERS_BY_KEY",
    "MODULE",
    "OPEN_STATUSES",
    "PRODUCTOS",
    "SCHEDULED_WARNING",
    "WAITS_FOR",
    "DwhState",
    "LaunchResult",
    "MasterRefresh",
    "RefreshStatus",
    "RefreshableMaster",
    "SequenceStatus",
    "follows",
    "scheduled_load_warning",
]
