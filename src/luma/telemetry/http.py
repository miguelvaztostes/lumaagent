"""Request correlation, access log and HTTP metrics as one ASGI middleware.

The access log has method, route template, status and duration: never the query string,
headers, body or path parameters (they can carry ids from other tenants or secrets).
"""

import contextvars
import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from luma.telemetry.metrics import observe_http

ACCESS = logging.getLogger("luma.access")
REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "luma_request_id", default=None
)
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
QUIET_ROUTES = frozenset({"/health", "/ready", "/metrics"})


class TelemetryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        token = REQUEST_ID.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            seconds = time.perf_counter() - started
            route = scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            method = str(scope.get("method", "GET"))
            observe_http(method, template, status_code, seconds)
            if template not in QUIET_ROUTES:
                ACCESS.info("%s %s %d %dms", method, template, status_code, round(seconds * 1000))
            REQUEST_ID.reset(token)
