"""Abastecimiento's «Ajuste de criterios» (key ``configuracion-costos``, 2026-12-09): the
thresholds of Costos the area adjusts without a deploy, as BI adjusts the quoter's in its own
«Ajuste de criterios» (key ``ajuste-costos``). Both carry that name since 2026-12-09: they will
hold more rules.

Today one parameter: the **novelty threshold** of the entries. A purchase entry whose price is
within it of its quotation, up or down, is correct and not a novelty (±1 % by default; it was
0.1 %). Changing it reclassifies at once every kept novelty: one now within it resolves itself
when it has no reason, one now beyond it is pending again; a reason someone gave stays. The
analysis of the entries and the daily job read the threshold in force.

The values and their history live in the tables of ``cost_settings`` (``cost_parameters`` and
``cost_settings_changes``), with their own entity (``parametro_costos``): BI's screen does not
show them and this one does not show BI's. The screen also shows, read only, BI's increment on
the cost of the General lists (0,4 %), the one an increase notice may add to its prices.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from app.core.errors import ForbiddenError, InvalidInputError
from app.modules.cost_settings.domain.entities import Change, Parameter, ParameterSpec
from app.modules.costs.application.access import CostAccess
from app.modules.costs.domain.entries import DEFAULT_THRESHOLD
from app.modules.costs.domain.modules import SETTINGS
from app.modules.costs.domain.novelties import reclassified
from app.modules.costs.domain.ports import (
    CostIncrement,
    NoveltyRepository,
    SettingsStore,
    ThresholdSource,
)
from app.modules.identity.domain.principal import Principal

# Entity of the change history of these parameters.
COSTS_PARAMETER = "parametro_costos"
NOVELTY_THRESHOLD = "umbral_novedad_entradas"
PERCENT = "porcentaje"
PARAMETERS: tuple[ParameterSpec, ...] = (
    ParameterSpec(
        NOVELTY_THRESHOLD,
        "Umbral de novedad de las entradas",
        "Diferencia máxima, hacia arriba o hacia abajo, entre el precio de una entrada y su "
        "cotización para que la línea sea correcta y no novedad (0,01 es ±1 %). Al cambiarlo, "
        "las novedades guardadas se reclasifican.",
        PERCENT,
        Decimal("0"),
        Decimal("0.1"),
    ),
)
PARAMETER_SPECS = {spec.key: spec for spec in PARAMETERS}
DEFAULTS = {NOVELTY_THRESHOLD: DEFAULT_THRESHOLD}
# Seconds the analysis and the job keep the values in force before reading them again.
CACHE_SECONDS = 30.0
NOTE_LENGTH = 500
_cache: dict[str, Any] = {}


def clear_cache() -> None:
    """Forget the values in force (a change here, or a test)."""

    _cache.clear()


class FixedThreshold:
    """A threshold that does not change (tests, and the services built with a number)."""

    def __init__(self, value: Decimal | float | str) -> None:
        self.value = Decimal(str(value))

    async def novelty_threshold(self) -> Decimal:
        return self.value


def threshold_source(threshold: Decimal | float | str | ThresholdSource) -> ThresholdSource:
    """A number becomes a fixed threshold; a source stays as it is."""

    if isinstance(threshold, Decimal | float | int | str):
        return FixedThreshold(threshold)
    return threshold


@dataclass(frozen=True)
class SettingsOverview:
    """What the screen shows."""

    parameters: tuple[Parameter, ...]
    changes: tuple[Change, ...]
    can_manage: bool
    # BI's increment on the cost of the General lists (``ajuste-costos``), read only.
    general_increment: Decimal | None = None


@dataclass(frozen=True)
class SettingsUpdate:
    """The parameters after a change and how many kept novelties it reclassified."""

    overview: SettingsOverview
    reclassified: int


class CostsSettingsService:
    """The parameters of Costos and the reclassification a new threshold brings."""

    def __init__(
        self,
        store: SettingsStore,
        access: CostAccess,
        novelties: NoveltyRepository,
        increment: CostIncrement | None = None,
        clock=lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            store (SettingsStore): Stored values and history (``cost_settings``' tables).
            access (CostAccess): ``configuracion-costos``'s ``read`` and ``manage``.
            novelties (NoveltyRepository): The kept novelties, to reclassify.
            increment (CostIncrement | None): BI's increment of the General lists, shown.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.store = store
        self.access = access
        self.novelties = novelties
        self.increment = increment
        self.clock = clock

    # --- the engine ---

    async def values(self) -> dict[str, Decimal]:
        """Every parameter in force: the stored value, else its default (cached a few
        seconds per process)."""

        found = _cache.get("values")
        if found is not None and time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return dict(found)
        stored = await self.store.parameters()
        values = {
            key: stored[key][0] if key in stored else default for key, default in DEFAULTS.items()
        }
        _cache.update(values=values, at=time.monotonic())
        return dict(values)

    async def novelty_threshold(self) -> Decimal:
        """The novelty threshold of the entries in force."""

        return (await self.values())[NOVELTY_THRESHOLD]

    async def reclassify(self) -> int:
        """Put every kept novelty on the side of the threshold in force; how many moved."""

        changes = reclassified(
            await self.novelties.kept_differences(), await self.novelty_threshold()
        )
        if changes:
            await self.novelties.apply_sync([], changes, self.clock())
        return len(changes)

    # --- the screen ---

    async def can_manage(self, principal: Principal) -> bool:
        return await self.access.manages(principal, SETTINGS)

    async def _require(self, principal: Principal, manage: bool = False) -> None:
        if manage and not await self.can_manage(principal):
            raise ForbiddenError("Solo quien gestiona el ajuste de criterios lo cambia")
        if not manage and not await self.access.reads(principal, SETTINGS):
            raise ForbiddenError("No tienes acceso al ajuste de criterios")

    async def _parameters(self) -> tuple[Parameter, ...]:
        stored = await self.store.parameters()
        result = []
        for spec in PARAMETERS:
            default = DEFAULTS[spec.key]
            if spec.key in stored:
                value, by, at = stored[spec.key]
                result.append(Parameter(spec, value, default, by, at))
            else:
                result.append(Parameter(spec, default, default))
        return tuple(result)

    async def _general_increment(self) -> Decimal | None:
        if self.increment is None:
            return None
        return await self.increment.general_increment()

    async def overview(self, principal: Principal) -> SettingsOverview:
        """The parameters in force, their latest changes and BI's cost increment.

        Raises:
            ForbiddenError: The caller neither reads nor manages ``configuracion-costos``.
        """

        await self._require(principal)
        return SettingsOverview(
            parameters=await self._parameters(),
            changes=tuple(await self.store.changes(entities=(COSTS_PARAMETER,))),
            can_manage=await self.can_manage(principal),
            general_increment=await self._general_increment(),
        )

    async def set_parameters(
        self, principal: Principal, values: Mapping[str, Any], note: str | None = None
    ) -> SettingsUpdate:
        """New values for some parameters, each within its range; a new novelty threshold
        reclassifies the kept novelties right away.

        Raises:
            ForbiddenError: The caller does not manage ``configuracion-costos``.
            InvalidInputError: An unknown parameter, a value that is not a number or out of
                its range, a note too long, or nothing to change.
        """

        await self._require(principal, manage=True)
        if not values:
            raise InvalidInputError("Envía al menos un parámetro")
        current = {item.spec.key: item for item in await self._parameters()}
        clean: dict[str, Decimal] = {}
        for key, raw in values.items():
            spec = PARAMETER_SPECS.get(key)
            if spec is None:
                raise InvalidInputError(f"Parámetro desconocido: {key}")
            try:
                value = Decimal(str(raw).strip().replace(",", "."))
            except (InvalidOperation, ValueError) as exc:
                raise InvalidInputError(f"{spec.label}: debe ser un número") from exc
            if not value.is_finite() or not spec.minimum <= value <= spec.maximum:
                raise InvalidInputError(
                    f"{spec.label}: debe estar entre {spec.minimum} y {spec.maximum}"
                )
            value = value.quantize(Decimal("0.000001"))
            if value != current[key].value:
                clean[key] = value
        if not clean:
            raise InvalidInputError("Los valores son los mismos de hoy: no hay nada que cambiar")
        text = " ".join((note or "").split()) or None
        if text is not None and len(text) > NOTE_LENGTH:
            raise InvalidInputError(f"La nota admite máximo {NOTE_LENGTH} caracteres")
        now = self.clock()
        changes = [
            Change(
                id=uuid4(),
                entity=COSTS_PARAMETER,
                ref=key,
                before={"value": str(current[key].value), "default": current[key].is_default},
                after={"value": str(value)},
                actor=principal.email,
                at=now,
                note=text,
            )
            for key, value in clean.items()
        ]
        await self.store.set_parameters(clean, principal.email, now, changes)
        clear_cache()
        moved = await self.reclassify() if NOVELTY_THRESHOLD in clean else 0
        return SettingsUpdate(await self.overview(principal), moved)


__all__ = [
    "COSTS_PARAMETER",
    "NOVELTY_THRESHOLD",
    "PARAMETERS",
    "CostsSettingsService",
    "FixedThreshold",
    "SettingsOverview",
    "SettingsUpdate",
    "clear_cache",
    "threshold_source",
]
