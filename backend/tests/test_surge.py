from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from app.identity.domain import Role
from tests.city import City
from tests.conftest import SignedIn, Sql


def surge(city: City, on: bool = True) -> int:
    reply = city.client.put("/api/v1/city/mode", json={"surge": on}, headers=city.staff)
    return reply.status_code


def strategies(sql: Sql) -> list[str]:
    return [name for (name,) in sql("SELECT strategy FROM dispatch_decisions ORDER BY id")]


def test_only_dispatchers_switch_it_and_it_is_recorded(
    city: City, signed_in: SignedIn, sql: Sql
) -> None:
    for role in (Role.CALLER, Role.DRIVER, Role.ADMIN):
        reply = city.client.put("/api/v1/city/mode", json={"surge": True}, headers=signed_in(role))
        assert reply.status_code == 403
    assert [surge(city), surge(city), surge(city, on=False)] == [200] * 3
    assert sql("SELECT action FROM audit_log ORDER BY id") == [("surge.on",), ("surge.off",)]


def test_the_queue_is_matched_together(city: City, sql: Sql) -> None:
    # One by one, the first case takes the middle unit and the second waits for the far one.
    city.add_hospital("General", beds=5)
    city.add_unit("middle", north=0.01)
    city.add_unit("far", north=-0.03)
    first = city.sos()
    second = city.sos(latitude="26.94")
    assert surge(city) == 200
    city.dispatch()
    assert city.show(first)["unit"] == "far"
    assert city.show(second)["unit"] == "middle"
    assert strategies(sql) == ["batch_optimal"] * 2
    url = f"/api/v1/incidents/{first}/decisions"
    [decision] = city.client.get(url, headers=city.staff).json()
    assert "Surge mode: chosen together with 1 other case(s)" in decision["reasons"]
    notes = {c["unit"]: c["note"] for c in decision["considered"]}
    assert notes == {"far": "Chosen", "middle": "Sent to another case"}


def test_one_case_or_normal_mode_is_served_as_usual(city: City, sql: Sql) -> None:
    for n in range(3):
        city.add_unit(f"unit{n}")
    surge(city)
    city.sos()
    city.dispatch()
    surge(city, on=False)
    city.sos()
    city.sos()
    city.dispatch()
    assert strategies(sql) == ["priority_aware"] * 3


def test_more_cases_than_units(city: City, sql: Sql) -> None:
    beds = city.add_hospital("General", beds=30) and 30
    city.add_hospital("Intensive", beds=0, bed="icu")
    for n in range(8):
        city.add_unit(f"unit{n}", north=n / 100, equipment="advanced" if n % 2 else "basic")
    urgent = [city.sos(awake="no") for _ in range(3)]
    for _ in range(12):
        city.sos()
    surge(city)
    city.dispatch()
    city.check_rules(beds)
    assert all(city.show(one)["unit"] for one in urgent)
    assert sql("SELECT count(*) FROM assignments") == [(8,)]


def test_a_failing_case_does_not_stop_the_others(
    city: City, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in range(3):
        city.add_unit(f"unit{n}")
    broken, *others = [city.sos() for _ in range(3)]
    normal = city.booker.search

    async def search(incident_id: int, at_least: int = 0) -> Any:
        if incident_id == broken:
            raise RuntimeError("bad row")
        return await normal(incident_id, at_least)

    monkeypatch.setattr(city.booker, "search", search)
    surge(city)
    city.dispatch()
    assert city.show(broken)["unit"] is None
    assert all(city.show(one)["unit"] for one in others)


def test_surge_rounds_and_drivers_at_the_same_time(city: City) -> None:
    """Drivers answer while rounds run, so choices go out of date in the middle of a round."""
    city.add_hospital("General", beds=100)
    names = [f"unit{n}" for n in range(6)]
    for name in names:
        city.add_unit(name)
    for _ in range(18):
        city.sos()
    surge(city)

    def work(name: str) -> None:
        for turn in range(6):
            trip = city.trip(name)
            if trip and trip["status"] == "offered":
                city.act(name, "reject" if turn % 3 == 2 else "accept", trip["id"])
                for step in ("arrive", "depart", "complete"):
                    city.act(name, step, trip["id"])

    def dispatch(_: int) -> None:
        for _ in range(8):
            city.dispatch()

    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(work, name) for name in names] + [
            pool.submit(dispatch, n) for n in range(2)
        ]
        for job in jobs:
            job.result()
    city.check_rules(beds=100)
