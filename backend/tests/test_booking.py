import asyncio
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.leader import DISPATCHER, lead
from app.dispatch.booking import Booker, Outcome
from app.dispatch.matching import PriorityAware
from app.dispatch.travel import Point, TravelTimes
from app.identity.domain import Role
from tests.city import City
from tests.conftest import SignedIn


def test_100_simultaneous_requests_for_20_units(city: City) -> None:
    for n in range(20):
        city.add_unit(f"A-{n}", north=n / 500)
    city.add_hospital("H", beds=12)

    async def several_bookers_at_once() -> None:
        # In production one copy works at a time; here five race, to test the guards alone.
        for _ in range(12):
            await asyncio.gather(*(city.dispatcher.serve_queue() for _ in range(5)))

    with ThreadPoolExecutor(101) as pool:
        racing = pool.submit(city.call, several_bookers_at_once)
        incidents = list(pool.map(lambda _: city.sos(), range(100)))
        racing.result()
    city.dispatch()

    assert len(set(incidents)) == 100
    active = "SELECT count(*), count(DISTINCT ambulance_id), count(DISTINCT incident_id)"
    assert city.sql(f"{active} FROM assignments WHERE status = 'offered'") == [(20, 20, 20)]
    assert city.sql("SELECT available FROM bed_inventory") == [(0,)]
    city.check_rules(beds=12)


def test_dispatcher_books_when_run_as_its_own_program(
    city: City, database_url: str, redis_url: str
) -> None:
    """Here the whole app is loaded, which hides anything the real program forgets."""
    city.add_unit("A-1")
    city.add_hospital("H", beds=1)
    incident = city.sos()
    addresses = {"DATABASE_URL": database_url, "REDIS_URL": redis_url}
    program = subprocess.Popen(
        [sys.executable, "-m", "app.dispatch.worker"], env=os.environ | addresses
    )
    try:
        give_up = time.monotonic() + 60  # a busy machine may take long to start a program
        while city.show(incident)["status"] != "offered" and time.monotonic() < give_up:
            city.sql("UPDATE ambulances SET last_seen_at = now() WHERE status = 'available'")
            time.sleep(0.2)
    finally:
        program.kill()
        program.wait()
    assert city.show(incident)["status"] == "offered"
    city.check_rules(beds=1)


def test_full_trip(city: City) -> None:
    city.add_unit("A-1")
    city.add_hospital("H", beds=1)
    incident = city.sos()
    city.dispatch()
    assert city.show(incident)["status"] == "offered"
    trip = city.trip("A-1")
    assert trip and trip["hospital"]["name"] == "H"
    assert trip["travel_seconds"] == 0  # the unit starts where the patient is
    assert 0 < trip["seconds_to_answer"] <= 30

    assert city.act("A-1", "arrive") == 409  # not accepted yet
    assert city.act("A-1", "accept") == 200
    assert city.act("A-1", "accept") == 200  # a second tap does no harm
    assert city.act("A-1", "arrive") == 200
    assert city.act("A-1", "arrive") == 409  # a second tap must not skip a step
    assert city.act("A-1", "depart") == 200
    assert city.act("A-1", "complete") == 200

    done = city.show(incident)
    assert (done["status"], done["unit"], done["hospital"]) == ("completed", "A-1", "H")
    assert city.trip("A-1") is None
    assert city.sql("SELECT status FROM ambulances") == [("available",)]
    assert city.sql("SELECT status FROM bed_holds") == [("used",)]
    city.check_rules(beds=1)


def test_rejected_offer_goes_to_the_next_unit_and_never_back(city: City) -> None:
    city.add_unit("near", north=0.01)
    city.add_unit("far", north=0.05)
    city.add_hospital("H", beds=1)
    incident = city.sos()
    city.dispatch()
    assert city.act("near", "reject") == 204
    city.dispatch()
    assert city.show(incident)["unit"] == "far"
    assert city.act("far", "reject") == 204
    city.dispatch()
    assert city.show(incident)["status"] == "requested"  # both have refused it
    city.check_rules(beds=1)


def test_silent_driver_is_replaced_and_taken_offline(city: City) -> None:
    city.add_unit("silent", north=0.01)
    city.add_unit("awake", north=0.05)
    incident = city.sos()
    city.dispatch()
    trip = city.trip("silent")
    assert trip
    city.sql("UPDATE assignments SET offer_expires_at = now()")
    assert city.act("silent", "accept", trip["id"]) == 409  # too late, even before the sweep
    city.dispatch()
    assert city.show(incident)["unit"] == "awake"
    assert city.sql("SELECT status FROM ambulances WHERE registration = 'silent'") == [("offline",)]
    assert city.act("silent", "accept", trip["id"]) == 409

    assert city.act("awake", "accept") == 200
    assert city.act("silent", "arrive", trip["id"]) == 409  # no longer their patient
    assert city.show(incident)["status"] == "accepted"


@pytest.mark.parametrize("change", ["unit booked by someone else", "caller cancels"])
def test_changes_while_choosing_are_noticed(
    city: City, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Road times are fetched without a lock, so anything may happen meanwhile."""
    city.add_unit("A-1")
    city.add_hospital("H", beds=2)
    ours, theirs = city.sos(), city.sos()
    rival_booker = Booker(
        city.booker.sessions,
        TravelTimes(None),
        PriorityAware(),
        city.booker.settings,
        city.booker.live,
    )
    to_one = city.booker.travel.to_one

    async def slow(starts: list[Point], end: Point) -> list[float]:
        if change == "caller cancels":
            async with city.booker.sessions() as session:
                await session.execute(
                    text("UPDATE incidents SET status = 'cancelled' WHERE id = :id"), {"id": ours}
                )
                await session.commit()
        else:
            assert await rival_booker.find_unit(theirs) == Outcome.OFFERED
        return await to_one(starts, end)

    monkeypatch.setattr(city.booker.travel, "to_one", slow)
    outcome = city.call(city.booker.find_unit, ours)
    if change == "caller cancels":
        assert outcome == Outcome.NOT_WAITING
        assert city.sql("SELECT status FROM ambulances") == [("available",)]
    else:
        assert outcome == Outcome.UNITS_TAKEN
        assert city.show(ours)["status"] == "requested"
    city.check_rules(beds=2)


def test_drivers_cannot_touch_each_others_trips(city: City) -> None:
    city.add_unit("A-1")
    city.sos()
    city.dispatch()
    trip = city.trip("A-1")
    city.add_unit("A-2")
    assert trip and city.act("A-2", "accept", trip["id"]) == 404


def test_units_that_went_quiet_get_no_offers(city: City) -> None:
    city.add_unit("A-1")
    city.sql("UPDATE ambulances SET last_seen_at = now() - interval '31 s'")
    incident = city.sos()
    city.dispatch()
    assert city.show(incident)["status"] == "requested"
    place = {"latitude": 26.91, "longitude": 75.79}
    url = "/api/v1/ambulances/mine/position"
    assert city.client.post(url, json=place, headers=city.drivers["A-1"]).status_code == 204
    city.dispatch()
    assert city.show(incident)["status"] == "offered"


def test_p1_is_served_before_older_minor_cases(city: City) -> None:
    minor = city.sos(kind="transfer")
    critical = city.sos(breathing="no")
    city.dispatch()  # nobody is free
    city.add_unit("A-1")
    city.dispatch()
    assert city.show(critical)["status"] == "offered"
    assert city.show(minor)["status"] == "requested"


def test_p1_finds_an_advanced_unit_behind_many_basic_ones(city: City) -> None:
    for n in range(12):
        city.add_unit(f"basic-{n}", north=0.001 * (n + 1))
    city.add_unit("advanced", north=0.03, equipment="advanced")
    incident = city.sos(awake="no")
    city.dispatch()
    assert city.show(incident)["unit"] == "advanced"
    url = f"/api/v1/incidents/{incident}/decisions"
    [decision] = city.client.get(url, headers=city.staff).json()
    assert decision["unit"] == "advanced"
    assert "Advanced unit, close enough for a P1" in decision["reasons"]
    assert city.client.get(url, headers=city.drivers["advanced"]).status_code == 403


def test_hospital_with_the_right_specialty_wins_over_a_nearer_one(city: City) -> None:
    city.add_unit("A-1")
    city.add_unit("A-2")
    city.add_hospital("Near", beds=5, bed="icu")
    city.add_hospital("Heart", beds=1, north=0.05, bed="icu", specialty="cardiac")
    first, second = city.sos(kind="chest_pain"), city.sos(kind="chest_pain")
    city.dispatch()
    assert city.show(first)["hospital"] == "Heart"
    assert city.show(second)["hospital"] == "Near"  # a bed elsewhere beats no bed


def test_unit_goes_without_a_bed_and_one_is_found_later(city: City) -> None:
    city.add_unit("A-1")
    hospital = city.add_hospital("Full", beds=0)
    incident = city.sos()
    city.dispatch()
    assert (city.show(incident)["unit"], city.show(incident)["hospital"]) == ("A-1", None)
    city.sql("UPDATE bed_inventory SET available = 1 WHERE hospital_id = :id", id=hospital)
    city.dispatch()
    assert city.show(incident)["hospital"] == "Full"
    city.check_rules(beds=1)


def test_bed_holds_renew_during_a_trip_and_end_without_one(city: City) -> None:
    city.add_unit("A-1")
    city.add_hospital("H", beds=1)
    city.sos()
    city.dispatch()
    city.sql("UPDATE bed_holds SET expires_at = now() - interval '1 s'")
    city.dispatch()
    assert city.sql("SELECT status, expires_at > now() FROM bed_holds") == [("held", True)]
    city.act("A-1", "reject")
    city.sql("UPDATE bed_holds SET expires_at = now() - interval '1 s'")
    city.dispatch()
    assert city.sql("SELECT status FROM bed_holds") == [("released",)]
    city.check_rules(beds=1)


def test_one_broken_incident_does_not_stop_the_others(
    city: City, monkeypatch: pytest.MonkeyPatch
) -> None:
    city.add_unit("A-1")
    broken, fine = city.sos(breathing="no"), city.sos()
    search = city.booker.search

    async def sometimes(incident_id: int, at_least: int) -> Any:
        if incident_id == broken:
            raise RuntimeError("broken")
        return await search(incident_id, at_least)

    monkeypatch.setattr(city.booker, "search", sometimes)
    city.dispatch()
    assert city.show(fine)["status"] == "offered"
    assert city.sql("SELECT id FROM incidents WHERE next_attempt_at > now()") == [(broken,)]


def test_cases_served_side_by_side_still_go_in_order(city: City) -> None:
    """Twelve cases are searched for at the same time, but only three units are free."""
    for n in range(3):
        city.add_unit(f"unit{n}", north=n / 100)
    minor = [city.sos() for _ in range(6)]
    serious = [city.sos(kind="accident") for _ in range(4)]
    urgent = [city.sos(breathing="no") for _ in range(2)]
    # Make the newest of the serious cases the one that has waited longest.
    city.sql(
        "UPDATE incidents SET created_at = now() - interval '5 min' WHERE id = :i", i=serious[3]
    )
    city.dispatch()
    served = [one for one in minor + serious + urgent if city.show(one)["unit"]]
    assert served == [serious[3], *urgent]


def test_the_last_bed_goes_to_the_most_urgent_case(city: City) -> None:
    """Booked side by side in one round, many times over, so that luck cannot hide a mistake."""
    near = city.add_hospital("Near", beds=0, bed="icu")
    city.add_hospital("Far", beds=100, bed="icu", north=0.05)
    for n in range(8):
        city.add_unit(f"unit{n}", north=n / 100)
    for _ in range(5):
        city.sql("UPDATE bed_inventory SET available = 1 WHERE hospital_id = :id", id=near)
        minor = [city.sos(kind="chest_pain") for _ in range(6)]  # P2, also needs intensive care
        urgent = city.sos(breathing="no")
        city.dispatch()
        assert city.show(urgent)["hospital"] == "Near"
        assert {city.show(one)["hospital"] for one in minor} == {"Far"}
        for one in (*minor, urgent):
            city.client.post(f"/api/v1/incidents/{one}/cancel", headers=city.staff)


def test_a_unit_given_to_another_case_is_explained(city: City) -> None:
    city.add_unit("near")
    city.add_unit("far", north=0.02)
    first, second = city.sos(), city.sos()
    city.dispatch()
    assert [city.show(one)["unit"] for one in (first, second)] == ["near", "far"]
    url = f"/api/v1/incidents/{second}/decisions"
    [decision] = city.client.get(url, headers=city.staff).json()
    notes = {c["unit"]: c["note"] for c in decision["considered"]}
    assert notes == {"near": "Sent to another case", "far": "Chosen"}


def test_only_one_dispatcher_works_and_another_takes_over(city: City) -> None:
    class Counter:
        runs = 0

        async def run_once(self) -> None:
            self.runs += 1

    first, second = Counter(), Counter()

    async def go() -> tuple[int, int]:
        engine = city.client.app.state.engine  # type: ignore[attr-defined]
        one = asyncio.create_task(lead(engine, DISPATCHER, first.run_once, 0.01))
        await asyncio.sleep(0.5)
        two = asyncio.create_task(lead(engine, DISPATCHER, second.run_once, 0.01))
        await asyncio.sleep(0.5)
        while_waiting = second.runs
        one.cancel()
        await asyncio.sleep(1.5)
        two.cancel()
        await asyncio.gather(one, two, return_exceptions=True)
        return while_waiting, second.runs

    while_waiting, after = city.call(go)
    assert first.runs > 0
    assert while_waiting == 0
    assert after > 0


@pytest.mark.parametrize("seed", range(6))
def test_random_actions_never_lose_a_unit_or_a_bed(city: City, seed: int) -> None:
    """Drivers, callers and the dispatcher act in random order, some at the same time."""
    dice = random.Random(seed)  # noqa: S311
    names = [f"A-{n}" for n in range(4)]
    for n, name in enumerate(names):
        city.add_unit(name, north=n / 100)
    city.add_hospital("H", beds=6)
    city.add_hospital("I", beds=2, north=0.02)
    incidents: list[int] = []

    def driver_acts(name: str, action: str) -> None:
        trip = city.trip(name)
        if trip:
            assert city.act(name, action, trip["id"]) in (200, 204, 409)
        else:
            place = {"latitude": 26.91, "longitude": 75.79, "online": True}
            url = "/api/v1/ambulances/mine"
            reply = city.client.patch(url, json=place, headers=city.drivers[name])
            assert reply.status_code in (200, 409)

    def break_down(name: str) -> None:
        trip = city.trip(name)
        if trip:
            assert city.break_down(name, north=0.01, trip_id=trip["id"]) in (204, 409)

    def reassign(incident: int) -> None:
        assert city.reassign(incident) in (200, 409)

    def cancel(incident: int) -> None:
        url = f"/api/v1/incidents/{incident}/cancel"
        assert city.client.post(url, headers=city.staff).status_code in (200, 409)

    with ThreadPoolExecutor(8) as pool:
        for _ in range(15):
            if len(incidents) < 8:
                incidents.append(city.sos(breathing=dice.choice(["yes", "no"]), kind="illness"))
            if dice.random() < 0.2:
                city.sql("UPDATE assignments SET offer_expires_at = now()")
            jobs = [pool.submit(city.dispatch)]
            for name in names:
                likely = ["accept", "arrive", "depart", "complete"] * 2 + ["reject"]
                jobs.append(pool.submit(driver_acts, name, dice.choice(likely)))
            if dice.random() < 0.3:
                jobs.append(pool.submit(cancel, dice.choice(incidents)))
            if dice.random() < 0.3:
                jobs.append(pool.submit(break_down, dice.choice(names)))
            if dice.random() < 0.3:
                jobs.append(pool.submit(reassign, dice.choice(incidents)))
            for job in jobs:
                job.result()
            city.check_rules(beds=8)


def test_position_needs_a_unit(client: TestClient, signed_in: SignedIn) -> None:
    place = {"latitude": 26.91, "longitude": 75.79}
    url = "/api/v1/ambulances/mine/position"
    assert client.post(url, json=place, headers=signed_in(Role.DRIVER)).status_code == 404
