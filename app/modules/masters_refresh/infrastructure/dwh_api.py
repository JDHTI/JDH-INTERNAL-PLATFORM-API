"""The client of ``dwh-api``'s sequences: launch one and read its state.

Contract proposed by the DWH team (2026-12-07), server to server with ``X-API-Key`` (the key
never reaches the browser):

- ``POST /secuencias/{nombre}/lanzar`` (the only call that takes the key) → 202
  ``{secuencia, solicitada_at, estado, consultar}``, ``solicitada_at`` cut to the second; 409
  ``{"detail": {"secuencia", "motivo", "en_curso": [...]}}`` when that sequence (or another one
  sharing its dbt turn) is queued or running; 404 when it is not a manual one; 503 when
  systemd does not answer on the DWH server.
- ``GET /secuencias/{nombre}/estado`` → ``{secuencia, descripcion, estado, fase, detalle,
  solicitada_at, corrida_id, inicio, datos_listos, fin, duracion_s, codigo_salida,
  ultima_actualizacion_exitosa, duracion_tipica_s, systemd_disponible}``.

Implemented in DWH-MIGRATION-PLATFORM #178 (dwh-api, the service that takes the rep master).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.core.errors import DependencyUnavailableError, NotFoundError
from app.modules.masters_refresh.domain.entities import DwhState, LaunchResult, SequenceStatus

logger = logging.getLogger(__name__)


class DwhSequenceClient:
    """Launches a DWH sequence and reads its state through ``dwh-api``."""

    def __init__(
        self,
        base_url: str = "",
        api_key: str = "",
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the client.

        Args:
            base_url (str): ``dwh-api``'s URL; blank means not configured.
            api_key (str): Its ``X-API-Key`` (blank in development).
            timeout (float): Seconds per call (both answer at once).
            transport (httpx.AsyncBaseTransport | None): A fake transport (tests).
        """

        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = api_key or ""
        self.timeout = timeout
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    async def launch(self, sequence: str) -> LaunchResult:
        response = await self._call("POST", sequence, "lanzar")
        if response.status_code == 409:
            return LaunchResult(accepted=False, en_curso=_en_curso(response) or (sequence,))
        body = self._body(response, sequence)
        return LaunchResult(accepted=True, solicitada_at=_instant(body.get("solicitada_at")))

    async def state(self, sequence: str) -> SequenceStatus:
        body = self._body(await self._call("GET", sequence, "estado"), sequence)
        try:
            estado = DwhState(str(body.get("estado") or "").strip().lower())
        except ValueError as exc:
            logger.warning("masters refresh: dwh-api sent estado %r", body.get("estado"))
            raise DependencyUnavailableError("El DWH respondió un estado desconocido") from exc
        return SequenceStatus(
            estado=estado,
            descripcion=_text(body.get("descripcion")),
            fase=_text(body.get("fase")),
            detalle=_text(body.get("detalle")),
            corrida_id=_text(body.get("corrida_id")),
            solicitada_at=_instant(body.get("solicitada_at")),
            inicio=_instant(body.get("inicio")),
            datos_listos=_instant(body.get("datos_listos")),
            fin=_instant(body.get("fin")),
            duracion_s=_int(body.get("duracion_s")),
            codigo_salida=_int(body.get("codigo_salida")),
            ultima_actualizacion_exitosa=_instant(body.get("ultima_actualizacion_exitosa")),
            duracion_tipica_s=_int(body.get("duracion_tipica_s")),
        )

    async def _call(self, method: str, sequence: str, action: str) -> httpx.Response:
        if not self.configured:
            raise DependencyUnavailableError("El enlace con el DWH no está configurado")
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        url = f"{self.base_url}/secuencias/{quote(sequence, safe='')}/{action}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                return await client.request(method, url, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("masters refresh: dwh-api unreachable: %s", exc)
            raise DependencyUnavailableError(
                "No fue posible contactar al DWH; intenta de nuevo en unos minutos"
            ) from exc

    @staticmethod
    def _body(response: httpx.Response, sequence: str) -> dict[str, Any]:
        if response.status_code == 404:
            raise NotFoundError(f"El DWH no ofrece la secuencia {sequence}")
        if response.status_code >= 400:
            logger.warning(
                "masters refresh: dwh-api answered %s for %s", response.status_code, sequence
            )
            raise DependencyUnavailableError(
                f"El DWH respondió {response.status_code}; intenta de nuevo en unos minutos"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise DependencyUnavailableError("El DWH respondió algo que no es JSON") from exc
        if not isinstance(body, dict):
            raise DependencyUnavailableError("El DWH respondió algo inesperado")
        return body


def _en_curso(response: httpx.Response) -> tuple[str, ...]:
    """``detail.en_curso`` of a 409 (``{"detail": {"secuencia", "motivo", "en_curso"}}``)."""

    try:
        body = response.json()
    except ValueError:
        return ()
    detail = body.get("detail") if isinstance(body, dict) else None
    found = detail.get("en_curso") if isinstance(detail, dict) else None
    if not isinstance(found, list):
        return ()
    return tuple(str(item).strip() for item in found if str(item).strip())


def _text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _instant(value: Any) -> datetime | None:
    """An ISO-8601 instant; one without an offset is taken as UTC."""

    if not isinstance(value, str) or not value.strip():
        return None
    try:
        found = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if found.tzinfo is None:
        found = found.replace(tzinfo=UTC)
    return found


__all__ = ["DwhSequenceClient"]
