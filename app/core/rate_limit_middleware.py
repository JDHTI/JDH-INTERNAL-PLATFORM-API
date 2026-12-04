"""Rate limiting for every endpoint, by level (see ``rate_policy``).

It runs before routing and before the body is read, so a request over its budget costs a
Redis counter and nothing else. Each level has its own counter per client address: a screen
that fires many reads never uses up the budget of the changes.

When Redis does not answer (2026-12-04), the platform's own endpoints are let through
uncounted: they still need a session, and the limit only guards against abuse. During a deploy
the server's disk is busy, Redis took more than its timeout to answer, and people got «El
servicio de protección de tráfico no está disponible» (503) on ordinary screens. The public,
unauthenticated endpoints (``/public/``) still answer 503 then: there the limit is the defense.
"""

from __future__ import annotations

import logging
import time

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import DependencyUnavailableError
from app.core.public_guard import is_public_path, is_public_post
from app.core.rate_limit import check_limit
from app.core.rate_policy import get_policy

logger = logging.getLogger(__name__)
# At most one warning a minute while Redis is down: every request would log one otherwise.
_WARN_EVERY_SECONDS = 60.0
_last_warning = 0.0


def _warn_unavailable(exc: Exception) -> None:
    global _last_warning
    now = time.monotonic()
    if now - _last_warning >= _WARN_EVERY_SECONDS:
        _last_warning = now
        logger.warning("Rate limit not counted, requests let through: Redis unavailable (%s)", exc)


class RateLimitMiddleware:
    """Pure ASGI middleware: look up the level of the endpoint and count the request."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an application."""

        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Admit or turn away a request; websockets and lifespan events pass untouched."""

        if scope["type"] != "http" or is_public_post(scope):
            # The public form has its own, stricter guard, which already counted it.
            await self.app(scope, receive, send)
            return
        prefix = scope["app"].state.settings.API_PREFIX
        level = get_policy(prefix).level_for(scope["method"], scope["path"])
        if level is None:
            await self.app(scope, receive, send)
            return
        try:
            result = await check_limit(Request(scope, receive), level)
        except DependencyUnavailableError as exc:
            if is_public_path(scope):
                await JSONResponse({"detail": str(exc)}, status_code=503)(scope, receive, send)
                return
            # The platform's own endpoints go on uncounted (they still need a session).
            _warn_unavailable(exc.__cause__ or exc)
            await self.app(scope, receive, send)
            return
        headers = {
            "X-RateLimit-Policy": level,
            "X-RateLimit-Limit": str(result.limit),
            "X-RateLimit-Remaining": str(result.remaining),
        }
        if not result.allowed:
            logger.warning("Rate limit %s reached on %s %s", level, scope["method"], scope["path"])
            await JSONResponse(
                {"detail": "Se alcanzó el límite de solicitudes. Intenta más tarde."},
                status_code=429,
                headers={**headers, "Retry-After": str(result.retry_after)},
            )(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message.get("headers", []),
                    *((k.lower().encode(), v.encode()) for k, v in headers.items()),
                ]
            await send(message)

        await self.app(scope, receive, send_with_headers)


__all__ = ["RateLimitMiddleware"]
