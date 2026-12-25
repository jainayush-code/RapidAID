"""The live gateway, with real sockets, PostgreSQL and Redis."""

import asyncio
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.identity.domain import Role
from app.identity.security import create_access_token
from app.tracking import main, picture
from app.tracking.main import Gateway, create_app
from app.tracking.positions import Fix
from tests.city import CALM, LATITUDE, LONGITUDE, City
from tests.conftest import Headers, SignedIn, Sql


@pytest.fixture
def live(settings: Settings, client: TestClient) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as live_client:
        yield live_client


def gateway(live: TestClient) -> Gateway:
    found: Gateway = live.app.state.gateway  # type: ignore[attr-defined]
    return found


def sign_in(socket: WebSocketTestSession, who: Headers) -> None:
    socket.send_json({"token": who["Authorization"].removeprefix("Bearer ")})


def wait_for(socket: WebSocketTestSession, wanted: Callable[[Any], bool]) -> Any:
    """Read pictures until one matches."""
    for _ in range(8):
        latest = socket.receive_json()
        if wanted(latest):
            return latest
    raise AssertionError(f"never arrived; last was {latest}")


def closed_with(socket: WebSocketTestSession) -> int:
    with pytest.raises(WebSocketDisconnect) as closed:
        while True:
            socket.receive_json()
    return closed.value.code


@pytest.mark.parametrize("path", ["/ws/driver", "/ws/live"])
def test_a_valid_token_for_the_right_role_is_needed(
    live: TestClient, signed_in: SignedIn, path: str
) -> None:
    messages = ["not json", '{"token": "nonsense"}']
    wrong_role = signed_in(Role.CALLER if path == "/ws/driver" else Role.DRIVER)
    token = wrong_role["Authorization"].removeprefix("Bearer ")
    for message in [*messages, f'{{"token": "{token}"}}']:
        with live.websocket_connect(path) as socket:
            socket.send_text(message)
            assert closed_with(socket) == main.SIGN_IN_AGAIN


def test_connection_ends_with_its_token(
    live: TestClient, sql: Sql, signed_in: SignedIn, settings: Settings, monkeypatch: Any
) -> None:
    signed_in(Role.DISPATCHER)
    [(user_id,)] = sql("SELECT id FROM users")
    monkeypatch.setattr("app.identity.security.ACCESS_LIFETIME", timedelta(seconds=2))
    with live.websocket_connect("/ws/live") as socket:
        socket.send_json({"token": create_access_token(user_id, settings)})
        assert closed_with(socket) == main.SIGN_IN_AGAIN


def test_a_moving_unit_appears_on_the_map_and_in_the_database(city: City, live: TestClient) -> None:
    city.add_unit("A-1")
    with live.websocket_connect("/ws/live") as screen, live.websocket_connect("/ws/driver") as unit:
        sign_in(screen, city.staff)
        sign_in(unit, city.drivers["A-1"])
        unit.send_json({"latitude": 26.95, "longitude": 75.7})
        seen = wait_for(screen, lambda p: p["units"][0]["latitude"] == 26.95)
        assert seen["units"][0]["seen_seconds_ago"] <= 2

        assert unit.receive_json() == {"received": True}
        unit.send_json({"latitude": 95, "longitude": 75.7})  # off the planet
        assert closed_with(unit) == main.BAD_MESSAGE
        assert live.portal
        live.portal.call(gateway(live).positions.save)
    assert city.sql("SELECT latitude, longitude FROM ambulances") == [(26.95, 75.7)]


def test_callers_receive_only_their_own_trip(
    city: City, live: TestClient, signed_in: SignedIn
) -> None:
    city.add_unit("mine")
    city.add_hospital("H", beds=5)
    caller = signed_in(Role.CALLER)
    place = {"latitude": LATITUDE, "longitude": LONGITUDE}
    headers = caller | {"Idempotency-Key": "k" * 16}
    own = city.client.post("/api/v1/incidents", json=place | CALM, headers=headers).json()["id"]
    city.dispatch()
    city.add_unit("theirs")
    city.sos(breathing="no")
    city.dispatch()
    city.sql("UPDATE incidents SET waiting_since = now() - interval '61 s'")
    city.dispatch()

    with (
        live.websocket_connect("/ws/live") as caller_screen,
        live.websocket_connect("/ws/live") as staff_screen,
    ):
        sign_in(caller_screen, caller)
        sign_in(staff_screen, city.staff)
        seen = caller_screen.receive_json()
        everything = staff_screen.receive_json()
    assert [i["id"] for i in seen["incidents"]] == [own]
    assert [u["registration"] for u in seen["units"]] == ["mine"]
    assert seen["alerts"] == []
    assert len(everything["incidents"]) == len(everything["units"]) == 2
    assert [a["kind"] for a in everything["alerts"]] == ["p1_not_accepted"]
    assert "caller_id" not in str(everything)


def test_eta_counts_only_while_driving(city: City, live: TestClient) -> None:
    city.add_unit("A-1", north=0.05)  # 5.5 km: about 14 minutes by the estimate
    city.add_hospital("H", beds=1, north=0.01)
    city.sos()
    city.dispatch()
    with live.websocket_connect("/ws/live") as screen:
        sign_in(screen, city.staff)
        assert screen.receive_json()["incidents"][0]["eta_seconds"] is None  # only offered
        city.on_the_way("A-1")
        seen = wait_for(screen, lambda p: p["incidents"][0]["eta_seconds"] is not None)
        assert 800 < seen["incidents"][0]["eta_seconds"] < 900
        city.on_the_way("A-1", "arrive")
        wait_for(screen, lambda p: p["incidents"][0]["eta_seconds"] is None)


def test_driver_hears_about_an_offer_at_once(city: City, live: TestClient) -> None:
    city.add_unit("A-1")
    with live.websocket_connect("/ws/driver") as unit:
        sign_in(unit, city.drivers["A-1"])
        time.sleep(0.5)  # let the gateway register the driver
        incident = city.sos()
        started = time.monotonic()
        city.dispatch()
        assert unit.receive_json() == {"trip": "changed"}
        assert time.monotonic() - started < 2
        assert city.reassign(incident) == 200
        assert unit.receive_json() == {"trip": "changed"}


def test_the_map_survives_without_redis(city: City, live: TestClient) -> None:
    city.add_unit("A-1")
    broken = Redis.from_url("redis://127.0.0.1:1")
    gateway(live).positions.redis = broken
    with live.websocket_connect("/ws/live") as screen, live.websocket_connect("/ws/driver") as unit:
        sign_in(screen, city.staff)
        sign_in(unit, city.drivers["A-1"])
        unit.send_json({"latitude": 26.95, "longitude": 75.7})
        wait_for(screen, lambda p: p["units"][0]["latitude"] == 26.95)


def test_ten_screens_cost_the_same_as_one(
    city: City, live: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    take = picture.take

    async def counted(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return await take(*args)

    monkeypatch.setattr(main, "take", counted)
    with ExitStack() as stack:
        sockets = [stack.enter_context(live.websocket_connect("/ws/live")) for _ in range(10)]
        for socket in sockets:
            sign_in(socket, city.staff)
        calls = 0
        time.sleep(3)
        for socket in sockets:
            assert socket.receive_json()["units"] == []
    assert 2 <= calls <= 5


def test_saving_never_moves_a_unit_back_in_time_or_loses_a_report(
    city: City, live: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    city.add_unit("A-1")
    [(unit_id,)] = city.sql("SELECT id FROM ambulances")
    positions = gateway(live).positions
    assert live.portal
    old = Fix(1.0, 1.0, datetime.now(UTC) - timedelta(hours=1))
    positions.unsaved = {unit_id: old}
    live.portal.call(positions.save)
    assert city.sql("SELECT latitude FROM ambulances") == [(LATITUDE,)]

    fresh = Fix(2.0, 2.0, datetime.now(UTC))
    positions.unsaved = {unit_id: fresh}
    sessions = positions.sessions
    monkeypatch.setattr(positions, "sessions", None)
    with pytest.raises(TypeError):
        live.portal.call(positions.save)
    monkeypatch.setattr(positions, "sessions", sessions)
    live.portal.call(positions.save)
    assert city.sql("SELECT latitude FROM ambulances") == [(2.0,)]


def test_a_failing_task_keeps_going(settings: Settings) -> None:
    runs = 0

    async def broken() -> None:
        nonlocal runs
        runs += 1
        raise RuntimeError("broken")

    async def go() -> None:
        task = asyncio.create_task(Gateway(settings).forever(broken, 0.01))
        await asyncio.sleep(0.5)
        task.cancel()

    asyncio.run(go())
    assert runs > 1


def test_a_burst_of_reports_reaches_redis_and_an_outage_loses_none(live: TestClient) -> None:
    assert live.portal
    call, positions = live.portal.call, gateway(live).positions
    working = positions.redis
    positions.redis = Redis.from_url("redis://127.0.0.1:1")
    for unit in range(1000):
        positions.report(unit, 26.9, 75.8)
    call(positions.share)  # fails, and rests
    positions.report(7, 27.0, 75.8)  # newer than the one that could not be sent
    positions.redis, positions.resting_until = working, 0.0
    call(positions.share)
    positions.heard.clear()  # as after a restart: only Redis remembers
    found = call(positions.latest)
    assert len(found) == 1000
    assert found[7].latitude == 27.0
