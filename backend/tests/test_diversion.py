from concurrent.futures import ThreadPoolExecutor

import pytest

from app.dispatch.matching import Candidate, OnTheWay, WaitingIncident, worth_diverting
from app.fleet.domain import Equipment
from app.incidents.domain import Severity
from tests.city import City

P1 = WaitingIncident(1, Severity.P1, 0)
BASIC, ADVANCED = Equipment.BASIC, Equipment.ADVANCED


def driving(
    unit: int = 9,
    seconds: float = 200,
    equipment: Equipment = BASIC,
    severity: int = 3,
    left: float = 600,
    before: bool = False,
) -> OnTheWay:
    return OnTheWay(Candidate(unit, equipment, seconds), Severity(severity), left, before)


@pytest.mark.parametrize(
    ("free", "on_the_way", "chosen"),
    [
        (None, driving(), True),
        (Candidate(1, BASIC, 501), driving(), True),
        (Candidate(1, BASIC, 499), driving(), False),
        (None, driving(severity=2), False),
        (None, driving(left=120), False),
        (None, driving(before=True), False),
        (Candidate(1, ADVANCED, 800), driving(), False),
        (Candidate(1, ADVANCED, 800), driving(equipment=ADVANCED), True),
    ],
    ids=[
        "nothing is free",
        "saves enough",
        "saves too little",
        "the other case is serious",
        "almost there",
        "that patient lost one before",
        "basic does not replace advanced",
        "a closer advanced one does",
    ],
)
def test_when_a_unit_is_called_back(
    free: Candidate | None, on_the_way: OnTheWay, chosen: bool
) -> None:
    assert (worth_diverting(P1, free, [on_the_way]) is not None) is chosen


def test_only_a_p1_calls_a_unit_back_and_it_takes_the_best_one() -> None:
    serious = WaitingIncident(1, Severity.P2, 9999)
    assert worth_diverting(serious, None, [driving()]) is None
    units = [driving(1, 100), driving(2, 300, ADVANCED), driving(3, 250, ADVANCED)]
    best = worth_diverting(P1, None, units)
    assert best and best.candidate.ambulance_id == 3


def on_a_minor_trip(city: City, name: str = "A-1", north: float = 0.0) -> int:
    city.add_unit(name, north=north)
    minor = city.sos(latitude="26.95")  # 4 km away
    city.dispatch()
    city.on_the_way(name)
    return minor


def test_a_p1_gets_the_unit_and_the_minor_case_keeps_its_place(city: City) -> None:
    city.add_hospital("General", beds=2)
    city.add_hospital("Intensive", beds=1, bed="icu")
    minor = on_a_minor_trip(city)
    urgent = city.sos(breathing="no")
    city.dispatch()
    trip = city.trip("A-1")
    assert trip and trip["incident_id"] == urgent and trip["called_back"]
    waiting = city.show(minor)
    assert (waiting["status"], waiting["diverted"]) == ("requested", True)
    assert waiting["hospital"] == "General"  # the bed is kept
    [decision, *_] = city.client.get(
        f"/api/v1/incidents/{urgent}/decisions", headers=city.staff
    ).json()
    assert decision["strategy"] == "diversion"
    assert f"Called back from #{minor}, a P3, because this is a P1" in decision["reasons"]
    city.check_rules(beds=3)
    # The next unit to come online goes to the patient who had to wait.
    city.add_unit("A-2")
    city.dispatch()
    assert city.show(minor)["unit"] == "A-2"


def test_the_same_patient_is_never_left_twice(city: City) -> None:
    minor = on_a_minor_trip(city)
    city.sos(breathing="no")
    city.dispatch()
    city.on_the_way("A-1", "arrive")
    city.add_unit("A-2", north=0.001)
    city.dispatch()
    city.on_the_way("A-2")
    city.sos(breathing="no")
    city.dispatch()
    assert city.show(minor)["unit"] == "A-2"


def test_a_driver_may_refuse_and_the_unit_is_free_again(city: City) -> None:
    minor = on_a_minor_trip(city)
    urgent = city.sos(breathing="no")
    city.dispatch()
    assert city.act("A-1", "reject") == 204
    city.dispatch()
    assert city.show(minor)["unit"] == "A-1"
    assert city.show(urgent)["status"] == "requested"
    city.check_rules(beds=0)


def test_it_can_be_switched_off(city: City, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(city.booker.settings, "diversion", False)
    minor = on_a_minor_trip(city)
    urgent = city.sos(breathing="no")
    city.dispatch()
    assert city.show(minor)["status"] == "accepted"
    assert city.show(urgent)["status"] == "requested"


def test_drivers_act_while_units_are_called_back(city: City) -> None:
    """Arriving and being called back at the same moment must never give one unit two trips."""
    city.add_hospital("General", beds=100)
    city.add_hospital("Intensive", beds=100, bed="icu")
    names = [f"unit{n}" for n in range(5)]
    for name in names:
        city.add_unit(name)
    for _ in range(4):
        for _ in range(3):
            city.sos(latitude="26.95")
        for _ in range(2):
            city.sos(breathing="no")

        def work(name: str) -> None:
            for _ in range(4):
                if trip := city.trip(name):
                    for step in ("accept", "arrive", "depart", "complete"):
                        city.act(name, step, trip["id"])

        with ThreadPoolExecutor(7) as pool:
            jobs = [pool.submit(city.dispatch) for _ in range(2)]
            jobs += [pool.submit(work, name) for name in names]
            for job in jobs:
                job.result()
        city.check_rules(beds=200)
