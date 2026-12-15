"""Notifications endpoints (``/notifications``), with the intranet's payloads.

- The bell and push are for anyone signed in (``router``).
- Strapi's ingestion has no session: a shared secret in ``X-Jdh-Ingest-Secret`` guards
  the whole ``ingest_router``, compared in constant time; empty secret, ingestion off.
- ``POST /test`` (temporary): TI's administrators send a test notice to one area.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
from datetime import date, datetime
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.core.logging import logger
from app.modules.identity.application.service import IdentityService
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import (
    get_current_principal,
    websocket_origin_allowed,
    websocket_principal,
)
from app.modules.notifications.application.live import NotificationLive, TooManyConnections
from app.modules.notifications.application.service import (
    MAX_PAGE_SIZE,
    NotificationService,
    Upload,
    item_json,
)
from app.modules.notifications.domain.entities import AudienceType, IngestCommand, Scope, Source
from app.modules.notifications.domain.ports import LiveSubscription

_service = Depends(Provide[ApplicationContainer.v1_container.notification_service])
_live = Depends(Provide[ApplicationContainer.v1_container.notification_live])
_identity = Depends(Provide[ApplicationContainer.v1_container.identity_service])
_principal = Depends(get_current_principal)

# Close codes of the live channel (the UI tells them apart).
WS_UNAUTHENTICATED = 4401
WS_FORBIDDEN = 4403
WS_IDLE = 4408
WS_TOO_MANY = 4429
WS_DISABLED = 4503


async def require_ingest_secret(
    request: Request,
    secret: str | None = Header(None, alias="X-Jdh-Ingest-Secret"),
) -> None:
    """Let Strapi in with the shared secret; nobody else.

    Raises:
        HTTPException: 503 when the secret is not configured, 401 when it does not match.
    """

    expected = request.app.state.settings.NOTIFICATIONS_INGEST_SECRET.get_secret_value()
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "La ingesta está desactivada")
    if not secret or not hmac.compare_digest(secret.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Secreto de ingesta inválido")


router = APIRouter()
ingest_router = APIRouter(dependencies=[Depends(require_ingest_secret)])


# --- Schemas (the intranet's names) ---


class NotificationResponse(BaseModel):
    id: UUID
    titulo: str
    resumen: str | None
    href: str
    fuente: Literal["NOTICIA", "EVENTO", "CERTIFICADO", "PQRSF", "PLATAFORMA"]
    # A platform notice: its type of the catalog and the values the module attached.
    tipo: str | None = None
    datos: dict[str, Any] | None = None
    leida: bool
    creada_en: datetime


class FeedResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    page: int
    pageSize: int  # noqa: N815 - the intranet's contract
    no_leidas: int


class CountResponse(BaseModel):
    no_leidas: int


class PublicKeyResponse(BaseModel):
    clave: str | None


class SubscriptionRequest(BaseModel):
    endpoint: str = Field(max_length=2000)
    p256dh: str = Field(max_length=255)
    auth: str = Field(max_length=255)
    expirationTime: datetime | None = None  # noqa: N815


class AudienceRequest(BaseModel):
    tipo: Literal["TODOS", "SEDE", "AREA", "EMPLEADOS"]
    valores: list[str] = Field(default_factory=list, max_length=200)


class IngestRequest(BaseModel):
    """What Strapi sends on publish (the intranet's ``IngestNotificacionDto``)."""

    fuente: Literal["NOTICIA", "EVENTO", "CERTIFICADO"]
    fuenteId: str = Field(min_length=1, max_length=255)  # noqa: N815
    slug: str | None = Field(None, max_length=255)
    titulo: str = Field(min_length=1, max_length=200)
    resumen: str | None = Field(None, max_length=500)
    idempotencyKey: str = Field(min_length=8, max_length=255)  # noqa: N815
    audiencia: AudienceRequest
    programadaPara: datetime | None = None  # noqa: N815
    recordatorioDiasAntes: int | None = Field(None, ge=1, le=60)  # noqa: N815
    fechaEvento: date | None = None  # noqa: N815
    publicadoPor: str | None = Field(None, max_length=200)  # noqa: N815


class IngestResponse(BaseModel):
    id: UUID
    estado: str
    duplicada: bool
    destinatarios: int | None
    recordatorioId: UUID | None  # noqa: N815


class TestNoticeResponse(BaseModel):
    id: UUID
    area: str
    destinatarios: int


# --- The bell ---


_scope = Query(
    None,
    alias="ambito",
    description="Una sola campana: `workspace` (avisos de los módulos) o `general` (Strapi)",
)


@router.get("", response_model=FeedResponse)
@inject
async def feed(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=MAX_PAGE_SIZE, alias="pageSize"),
    unread_only: bool = Query(False, alias="soloNoLeidas"),
    scope: Scope | None = _scope,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> dict[str, Any]:
    """Notificaciones de quien llama, de la más reciente a la más antigua (sin las eliminadas)."""

    result = await service.feed(principal, page, page_size, unread_only, scope)
    return {
        "items": [
            item_json(item.notification, item.recipient_href, item.read, item.received_at)
            for item in result.items
        ],
        "total": result.total,
        "page": result.page,
        "pageSize": result.page_size,
        "no_leidas": result.unread,
    }


@router.get("/count", response_model=CountResponse)
@inject
async def count(
    scope: Scope | None = _scope,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> dict[str, int]:
    """Cuántas notificaciones no ha leído quien llama (el número de la campana)."""

    return {"no_leidas": await service.unread_count(principal, scope)}


@router.patch("/read", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def read_all(
    scope: Scope | None = _scope,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Marca todas como leídas (las de una campana con `ambito`)."""

    await service.mark_read(principal, None, scope)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def dismiss_read(
    scope: Scope | None = _scope,
    every: bool = Query(
        False, alias="todas", description="Vaciar la campana: también las no leídas"
    ),
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Elimina de la campana todas las ya leídas, o con `todas=true` la vacía por completo
    (las de una campana con `ambito`). El job diario las borra de forma definitiva."""

    await service.dismiss(principal, None, scope, include_unread=every)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def dismiss_one(
    notification_id: UUID,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Elimina una de la campana de quien llama (sin efecto si no es suya)."""

    await service.dismiss(principal, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def read_one(
    notification_id: UUID,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Marca una como leída (sin efecto si no es de quien llama)."""

    await service.mark_read(principal, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{notification_id}/attachment")
@inject
async def attachment(
    notification_id: UUID,
    inline: bool = Query(False, description="Abrirlo en el navegador"),
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """El adjunto de una notificación de la campana de quien llama (404 si no es suya)."""

    found = await service.attachment(principal, notification_id)
    disposition = "inline" if inline else "attachment"
    return Response(
        content=found.content,
        media_type=found.content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(found.name)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- TI's test notices (temporary) ---

_attachment = File(None, description="PDF, imagen, Excel o Word (opcional)")


@router.post("/test", response_model=TestNoticeResponse)
@inject
async def send_test(
    area: str = Form(min_length=1, max_length=100),
    titulo: str = Form(min_length=1, max_length=200),
    mensaje: str = Form(min_length=1, max_length=500),
    incluirme: bool = Form(True),
    adjunto: UploadFile | None = _attachment,
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> dict[str, Any]:
    """Envía una notificación de prueba a todas las personas activas de un área (solo
    administradores; temporal). `adjunto` es opcional: PDF, imagen, Excel o Word."""

    upload = None
    if adjunto is not None and adjunto.filename:
        limit = service.guard.max_attachment_bytes if service.guard else 0
        upload = Upload(adjunto.filename, await adjunto.read(limit + 1))
    result = await service.send_test(principal, area, titulo, mensaje, upload, incluirme)
    return {"id": result.id, "area": area, "destinatarios": result.recipients}


# --- Live channel ---


async def _pump(websocket: WebSocket, subscription: LiveSubscription, lock: asyncio.Lock) -> None:
    while True:
        message = await subscription.get()
        async with lock:
            await websocket.send_json(message)


async def _read_client(websocket: WebSocket, lock: asyncio.Lock, idle_seconds: int) -> None:
    while True:
        try:
            message: Any = await asyncio.wait_for(websocket.receive_json(), idle_seconds)
        except TimeoutError:
            await websocket.close(code=WS_IDLE, reason="Sin actividad")
            return
        except ValueError:
            continue  # not JSON; ignore rather than drop the connection
        if isinstance(message, dict) and message.get("type") == "ping":
            # Neither Redis nor the database: an idle socket costs nothing but this reply.
            async with lock:
                await websocket.send_json({"type": "pong"})


async def _serve(
    websocket: WebSocket,
    service: NotificationService,
    channel: NotificationLive,
    principal: Principal,
    subscription: LiveSubscription,
) -> None:
    lock = asyncio.Lock()
    # Subscribed before counting: nothing raised in between is missed.
    async with channel.handshake():
        counts = await service.unread_counts(principal)
    async with lock:
        await websocket.send_json(
            {
                "type": "hello",
                "no_leidas": {scope.value: count for scope, count in counts.items()},
                "ping_every": channel.ping_seconds,
            }
        )
    tasks = {
        asyncio.create_task(_pump(websocket, subscription, lock)),
        asyncio.create_task(_read_client(websocket, lock, channel.idle_seconds)),
    }
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    for task in pending:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    for task in done:
        exc = task.exception()
        if exc is not None and not isinstance(exc, WebSocketDisconnect):
            raise exc


@router.websocket("/live")
@inject
async def live(
    websocket: WebSocket,
    service: NotificationService = _service,
    channel: NotificationLive = _live,
    identity: IdentityService = _identity,
) -> None:
    """Campanas en tiempo real de quien se conecta (un socket por pestaña, para ambas campanas).

    Servidor → cliente: ``hello`` (no leídas por campana y cada cuánto hacer ping),
    ``notification.created`` (la notificación, como en el feed), ``notification.read`` y
    ``notification.dismissed`` (otra pestaña la leyó o la eliminó; ``id`` nulo = todas, con
    su ``ambito``; al eliminar, ``todas: true`` = también las no leídas), ``sync.required``
    (volver a pedir el feed) y ``pong``.
    Cliente → servidor: ``{"type": "ping"}`` cada ``ping_every`` segundos.
    Cierres: 4401 sin sesión, 4403 origen no permitido, 4408 sin actividad, 4429 demasiadas
    pestañas, 4503 tiempo real apagado.
    """

    if not websocket_origin_allowed(websocket, identity.settings.cors_origins):
        await websocket.close(code=WS_FORBIDDEN, reason="Origen no permitido")
        return
    # Accept before refusing: a close sent during the handshake reaches the browser as a
    # bare 1006, and the UI needs the code to tell why.
    await websocket.accept()
    if not channel.enabled:
        await websocket.close(code=WS_DISABLED, reason="Tiempo real desactivado")
        return
    try:
        async with channel.handshake():
            principal = await websocket_principal(websocket, identity)
        if principal is None:
            await websocket.close(code=WS_UNAUTHENTICATED, reason="Autenticación requerida")
            return
        try:
            async with channel.connect(principal.user_id) as subscription:
                await _serve(websocket, service, channel, principal, subscription)
        except TooManyConnections:
            await websocket.close(code=WS_TOO_MANY, reason="Demasiadas pestañas abiertas")
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001 - one broken socket must not bubble up
        logger.error("Live bell connection ended: %s", exc)
        with contextlib.suppress(Exception):
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)


# --- Push ---


@router.get("/push/public-key", response_model=PublicKeyResponse)
@inject
async def public_key(
    _: Principal = _principal, service: NotificationService = _service
) -> dict[str, str | None]:
    """Clave VAPID para suscribir el navegador; ``null`` si push está apagado."""

    return {"clave": service.public_key()}


@router.post("/push/subscriptions", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def subscribe(
    body: SubscriptionRequest,
    user_agent: str | None = Header(None),
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Registra el navegador de quien llama para recibir push."""

    await service.subscribe(
        principal, body.endpoint, body.p256dh, body.auth, body.expirationTime, user_agent
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/push/subscriptions", status_code=status.HTTP_204_NO_CONTENT)
@inject
async def unsubscribe(
    endpoint: str = Query(max_length=2000),
    principal: Principal = _principal,
    service: NotificationService = _service,
) -> Response:
    """Da de baja un navegador de quien llama."""

    await service.unsubscribe(principal, endpoint)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Strapi ---


@ingest_router.post("", response_model=IngestResponse)
@inject
async def ingest(body: IngestRequest, service: NotificationService = _service) -> dict[str, Any]:
    """Ingesta desde Strapi al publicar; repetir con la misma clave no notifica dos veces."""

    result = await service.ingest(
        IngestCommand(
            source=Source(body.fuente),
            source_id=body.fuenteId,
            slug=body.slug,
            title=body.titulo,
            summary=body.resumen,
            idempotency_key=body.idempotencyKey,
            audience_type=AudienceType(body.audiencia.tipo),
            audience_values=body.audiencia.valores,
            scheduled_for=body.programadaPara,
            reminder_days_before=body.recordatorioDiasAntes,
            event_date=body.fechaEvento,
            published_by=body.publicadoPor,
        )
    )
    return {
        "id": result.id,
        "estado": result.status.value,
        "duplicada": result.duplicate,
        "destinatarios": result.recipients,
        "recordatorioId": result.reminder_id,
    }


@ingest_router.get("/audiences")
@inject
async def audiences(service: NotificationService = _service) -> dict[str, Any]:
    """Sedes y áreas reales, para que el editor de Strapi elija la audiencia."""

    return await service.audiences()
