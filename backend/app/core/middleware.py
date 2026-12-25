"""Gives each request a trace ID, logs it, and turns crashes into a safe 500."""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_response
from app.core.logging import trace_id

log = logging.getLogger("app.request")
HEADER = "X-Trace-Id"
VALID = re.compile(r"[0-9a-f]{32}")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # A caller may pass an ID, but only a well-formed one may reach our logs.
        given = Headers(scope=scope).get(HEADER, "")
        current = given if VALID.fullmatch(given) else uuid4().hex
        token = trace_id.set(current)
        started = time.perf_counter()
        status = 0

        async def send_with_trace(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[HEADER] = current
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_trace)
            except Exception:
                log.exception("unhandled error")
                if status:  # the reply already started, so it cannot be replaced
                    raise
                response = error_response(500, "internal_error", "Something went wrong")
                await response(scope, receive, send_with_trace)
        finally:
            fields = {
                "method": scope["method"],
                "path": scope["path"],
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
            # Health checks run every few seconds and would drown everything else.
            level = logging.DEBUG if scope["path"].startswith("/health") else logging.INFO
            log.log(level, "request", extra={"fields": fields})
            trace_id.reset(token)
