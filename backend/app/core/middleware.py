"""Gives each request a trace, logs it, and turns crashes into a safe answer."""

import logging
import re
import secrets
import time
from contextlib import AbstractContextManager

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, Span, SpanContext, SpanKind, Status, StatusCode
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.db import is_outage
from app.core.errors import error_response
from app.core.telemetry import (
    continue_trace,
    current_trace_id,
    request_seconds,
    tracer,
)

log = logging.getLogger("app.request")
HEADER = "X-Trace-Id"
VALID = re.compile(r"[0-9a-f]{32}")
QUIET = ("/health",)  # every few seconds, and would drown everything else


def begin(scope: Scope) -> AbstractContextManager[Span]:
    headers = Headers(scope=scope)
    context = continue_trace(headers.get("traceparent"))
    given = headers.get(HEADER, "")
    if not trace.get_current_span(context).get_span_context().is_valid and VALID.fullmatch(given):
        # Only a well-formed ID may reach our logs.
        parent = SpanContext(
            int(given, 16),
            secrets.randbits(63) + 1,
            is_remote=True,
            trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
        )
        context = trace.set_span_in_context(NonRecordingSpan(parent), context)
    if scope["path"].startswith(QUIET):
        known = trace.get_current_span(context).get_span_context()
        trace_id = known.trace_id or secrets.randbits(127) + 1
        ids = SpanContext(trace_id, secrets.randbits(63) + 1, is_remote=False)
        return trace.use_span(NonRecordingSpan(ids))
    return tracer.start_as_current_span(scope["method"], context, SpanKind.SERVER)


def route_of(scope: Scope) -> str:
    """The pattern, such as /incidents/{incident_id}, so each ID is not its own line."""
    if "route" not in scope:
        return "unknown"  # anyone can invent addresses, which must not each become a metric
    names = {str(value): f"{{{name}}}" for name, value in scope.get("path_params", {}).items()}
    return "/".join(names.get(part, part) for part in scope["path"].split("/"))


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with begin(scope) as span:
            await self.handle(scope, receive, send, span)

    async def handle(self, scope: Scope, receive: Receive, send: Send, span: Span) -> None:
        started = time.perf_counter()
        status = 0

        async def send_with_trace(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[HEADER] = current_trace_id() or ""
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace)
        except Exception as error:
            outage = is_outage(error)
            if outage:
                log.error("database unavailable: %s", type(error).__name__)
            else:
                log.exception("unhandled error")
            span.set_status(Status(StatusCode.ERROR, type(error).__name__))
            if status:  # the reply already started, so it cannot be replaced
                raise
            response = (
                error_response(503, "unavailable", "The service is down. Nothing was saved")
                if outage
                else error_response(500, "internal_error", "Something went wrong")
            )
            await response(scope, receive, send_with_trace)
        finally:
            seconds = time.perf_counter() - started
            route = route_of(scope)
            span.update_name(f"{scope['method']} {route}")
            span.set_attribute("http.response.status_code", status)
            quiet = scope["path"].startswith(QUIET)
            if not quiet:
                labels = {"route": route, "method": scope["method"], "status": f"{status // 100}xx"}
                request_seconds.record(seconds, labels)
            fields = {
                "method": scope["method"],
                "path": scope["path"],
                "status": status,
                "duration_ms": round(seconds * 1000, 1),
            }
            level = logging.DEBUG if quiet else logging.INFO
            log.log(level, "request", extra={"fields": fields})
