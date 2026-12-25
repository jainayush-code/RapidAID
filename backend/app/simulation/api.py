"""Compares strategies on an invented day. Reads and writes nothing in the real city."""

import asyncio
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import lru_cache
from multiprocessing import get_context
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import allow
from app.simulation.city import Scenario, build
from app.simulation.compare import PUBLISHED, Published, Summary, summarise
from app.simulation.run import StrategyName, simulate

router = APIRouter(prefix="/simulations", tags=["simulator"])
Reader = Annotated[User, Depends(allow(Role.DISPATCHER, Role.ADMIN))]
CURVE_MINUTES = range(0, 61, 2)
WAITING_LIMIT = 5
days_waiting = 0


class DayResult(BaseModel):
    strategy: StrategyName
    summary: Summary
    reached: list[float]  # percent of patients reached within each of `minutes`


class SimulatedDay(BaseModel):
    scenario: Scenario
    seed: int
    incidents: int
    minutes: list[int]
    results: list[DayResult]


@lru_cache(maxsize=200)
def play(scenario: Scenario, seed: int) -> SimulatedDay:
    city = build(seed, scenario)
    results = []
    for strategy in StrategyName:
        served = simulate(city, strategy)
        within = [sum(s.response_seconds <= m * 60 for s in served) for m in CURVE_MINUTES]
        results.append(
            DayResult(
                strategy=strategy,
                summary=summarise(served),
                reached=[round(100 * count / len(served), 1) for count in within],
            )
        )
    return SimulatedDay(
        scenario=scenario,
        seed=seed,
        incidents=len(city.incidents),
        minutes=list(CURVE_MINUTES),
        results=results,
    )


@lru_cache
def other_process() -> ProcessPoolExecutor:
    """Simulating takes a third of a second of pure calculation. In this process it would
    hold up every SOS. The helper starts on first use, so it costs nothing until then."""
    return ProcessPoolExecutor(1, mp_context=get_context("spawn"))


@router.get("/day")
async def simulate_day(
    _: Reader, scenario: Scenario, seed: Annotated[int, Query(ge=1, le=9999)] = 1
) -> SimulatedDay:
    global days_waiting
    if days_waiting >= WAITING_LIMIT:
        raise HTTPException(503, "The simulator is busy. Try again in a few seconds")
    days_waiting += 1
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(other_process(), play, scenario, seed)
    except BrokenProcessPool:
        other_process.cache_clear()  # the next request starts a new helper
        raise HTTPException(503, "The simulator stopped. Try again") from None
    finally:
        days_waiting -= 1


@router.get("/published")
async def published(_: Reader) -> Published:
    """All strategies over 50 days, from the file that app.simulation.compare writes."""
    return Published.model_validate_json(PUBLISHED.read_bytes())
