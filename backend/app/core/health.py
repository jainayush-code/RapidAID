"""Liveness: is the process running? Readiness: can it accept an SOS?

PostgreSQL is required because every booking is decided there. Redis is not: without
it the live map degrades but an SOS must still work, so the API stays ready.
"""

import asyncio
import logging
from collections.abc import Awaitable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

router = APIRouter(prefix="/health", tags=["health"])
log = logging.getLogger(__name__)

State = Literal["up", "down"]


class Readiness(BaseModel):
    status: Literal["ready", "degraded", "unavailable"]
    database: State
    redis: State


async def ping_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        # Also proves that PostGIS is installed, which dispatch depends on.
        await connection.execute(text("SELECT postgis_version()"))


async def probe(name: str, check: Awaitable[object], timeout: float) -> State:  # noqa: ASYNC109
    try:
        await asyncio.wait_for(check, timeout)
    except Exception as error:
        log.warning("%s check failed: %s", name, type(error).__name__)
        return "down"
    return "up"


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", responses={503: {"model": Readiness}})
async def ready(request: Request, response: Response) -> Readiness:
    state = request.app.state
    limit = state.settings.health_timeout_seconds
    database, redis = await asyncio.gather(
        probe("database", ping_database(state.engine), limit),
        probe("redis", state.redis.ping(), limit),
    )
    if database == "down":
        response.status_code = 503
        return Readiness(status="unavailable", database=database, redis=redis)
    return Readiness(
        status="ready" if redis == "up" else "degraded", database=database, redis=redis
    )
