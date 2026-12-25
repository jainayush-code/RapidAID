"""Every error has the same shape: a code, a message and the trace ID."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.telemetry import current_trace_id
from app.dispatch.trips import OfferClosed
from app.incidents.domain import MoveNotAllowed
from app.incidents.service import NotPossible

CODES = {
    400: "bad_request",
    401: "not_signed_in",
    403: "not_allowed",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    429: "too_many_requests",
    503: "unavailable",
}


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "trace_id": current_trace_id()}}
    return JSONResponse(body, status_code=status, headers=headers)


async def on_http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101 - narrows the type for mypy
    code = CODES.get(error.status_code, "error")
    headers = dict(error.headers) if error.headers else None
    return error_response(error.status_code, code, str(error.detail), headers)


async def on_invalid_input(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101
    # Name the bad fields, but never repeat what the person typed: it may be medical.
    fields = ", ".join(".".join(str(part) for part in e["loc"]) for e in error.errors())
    return error_response(422, "invalid_input", f"Check these fields: {fields}")


async def on_move_not_allowed(_: Request, error: Exception) -> JSONResponse:
    return error_response(409, "move_not_allowed", str(error))


async def on_offer_closed(_: Request, error: Exception) -> JSONResponse:
    return error_response(409, "offer_closed", "This offer is no longer open")


async def on_not_possible(_: Request, __: Exception) -> JSONResponse:
    return error_response(409, "not_possible", "This case has changed. Look at it again")


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(OfferClosed, on_offer_closed)
    app.add_exception_handler(MoveNotAllowed, on_move_not_allowed)
    app.add_exception_handler(NotPossible, on_not_possible)
    app.add_exception_handler(HTTPException, on_http_error)
    app.add_exception_handler(RequestValidationError, on_invalid_input)
