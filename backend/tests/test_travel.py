"""Travel times against a pretend OSRM server."""

import asyncio
from collections.abc import Callable

import httpx2
import pytest

from app.dispatch.travel import FAILURES_TO_OPEN, TravelTimes, estimate

PATIENT, NEAR, FAR = (26.91, 75.79), (26.92, 75.79), (26.99, 75.79)
Reply = Callable[[httpx2.Request], httpx2.Response]


def ask(reply: Reply, times: int = 1) -> tuple[list[float], int]:
    calls = 0

    def count(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return reply(request)

    async def go() -> list[float]:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(count))
        travel = TravelTimes("http://osrm/", client)
        for _ in range(times):
            result = await travel.to_one([NEAR, FAR], PATIENT)
        await travel.close()
        return result

    return asyncio.run(go()), calls


def test_estimate_is_reasonable() -> None:
    assert estimate(PATIENT, PATIENT) == 0
    assert 160 < estimate(NEAR, PATIENT) < 190  # 1.1 km, longer by road, at 30 km/h


def test_road_times_are_asked_for_in_the_right_direction() -> None:
    def reply(request: httpx2.Request) -> httpx2.Response:
        # OSRM wants longitude first. The patient is last, and is the only destination.
        assert request.url.path.endswith("/75.79,26.92;75.79,26.99;75.79,26.91")
        assert dict(request.url.params) == {"sources": "0;1", "destinations": "2"}
        return httpx2.Response(200, json={"durations": [[120.5], [60]]})

    assert ask(reply) == ([120.5, 60.0], 1)


def test_from_one_reads_a_row() -> None:
    def reply(request: httpx2.Request) -> httpx2.Response:
        assert dict(request.url.params) == {"sources": "2", "destinations": "0;1"}
        return httpx2.Response(200, json={"durations": [[5, None]]})

    async def go() -> list[float]:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
        return await TravelTimes("http://osrm", client).from_one(PATIENT, [NEAR, FAR])

    assert asyncio.run(go()) == [5.0, estimate(PATIENT, FAR)]  # no road: estimated


@pytest.mark.parametrize(
    "reply",
    [
        lambda _: httpx2.Response(500),
        lambda _: httpx2.Response(200, text="not json"),
        lambda _: httpx2.Response(200, json={"code": "NoTable"}),
        lambda _: httpx2.Response(200, json={"durations": [[1]]}),
    ],
    ids=["error", "not json", "no table", "too few"],
)
def test_bad_answers_fall_back_then_osrm_is_left_alone(reply: Reply) -> None:
    result, calls = ask(reply, times=FAILURES_TO_OPEN + 5)
    assert result == [estimate(NEAR, PATIENT), estimate(FAR, PATIENT)]
    assert calls == FAILURES_TO_OPEN


def test_without_osrm_nothing_is_called() -> None:
    result = asyncio.run(TravelTimes(None).to_one([NEAR], PATIENT))
    assert result == [estimate(NEAR, PATIENT)]
    assert asyncio.run(TravelTimes("http://osrm").to_one([], PATIENT)) == []
