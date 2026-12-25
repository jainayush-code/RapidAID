import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from app.identity.domain import Role
from app.incidents.domain import Kind
from app.incidents.duplicates import ENOUGH, Report, alike, likeness
from tests.city import CALM, LATITUDE, LONGITUDE, City
from tests.conftest import Headers, SignedIn, Sql

BIKE = "Bike hit a truck near the station, rider is hurt"
SAME = "a bike has hit a truck at the station and the rider is hurt"


@pytest.mark.parametrize(
    ("new", "old", "metres", "seconds", "suggested"),
    [
        ((Kind.ACCIDENT, SAME), (Kind.ACCIDENT, BIKE), 60, 120, True),
        ((Kind.INJURY, SAME), (Kind.ACCIDENT, BIKE), 40, 60, True),
        ((Kind.ACCIDENT, None), (Kind.ACCIDENT, None), 50, 120, True),
        ((Kind.ACCIDENT, None), (Kind.ACCIDENT, None), 250, 120, False),
        (
            (Kind.ACCIDENT, "My arm is broken"),
            (Kind.ACCIDENT, "Woman with a cut head"),
            5,
            5,
            False,
        ),
        ((Kind.ILLNESS, None), (Kind.ACCIDENT, None), 5, 5, False),
        ((Kind.ACCIDENT, BIKE), (Kind.ACCIDENT, BIKE), 301, 5, False),
        ((Kind.ACCIDENT, BIKE), (Kind.ACCIDENT, BIKE), 5, 901, False),
    ],
)
def test_likeness(
    new: tuple[Kind, str | None],
    old: tuple[Kind, str | None],
    metres: float,
    seconds: float,
    suggested: bool,
) -> None:
    assert (likeness(Report(*new), Report(*old), metres, seconds) >= ENOUGH) is suggested


def test_alike_works_in_any_script() -> None:
    assert alike("आदमी सड़क पर बेहोश है", "एक आदमी सड़क पर बेहोश पड़ा है") > 0.6
    assert alike("abc", "") == 0.0


def link(city: City, one: int, other: int, who: Headers | None = None) -> int:
    return city.client.post(
        f"/api/v1/incidents/{one}/duplicate", json={"of": other}, headers=who or city.staff
    ).status_code


def unlink(city: City, one: int, who: Headers | None = None) -> int:
    return city.client.post(
        f"/api/v1/incidents/{one}/not-duplicate", headers=who or city.staff
    ).status_code


def test_a_later_report_is_suggested_but_nothing_happens_by_itself(city: City, sql: Sql) -> None:
    first = city.sos(kind="accident", note=BIKE)
    second = city.sos(kind="accident", note=SAME)
    far = city.sos(kind="accident", note=SAME, latitude=str(LATITUDE + 0.05))
    city.dispatch()
    city.dispatch()
    assert sql("SELECT incident_id, other_id FROM duplicate_suggestions") == [(second, first)]
    assert [city.show(one)["status"] for one in (first, second, far)] == ["requested"] * 3


def test_closing_a_duplicate_frees_its_unit_and_keeps_the_worse_severity(city: City) -> None:
    city.add_hospital("H", beds=3, bed="trauma")
    city.add_unit("A-1")
    city.add_unit("A-2", north=0.01)
    first = city.sos(kind="accident")
    second = city.sos(kind="accident", awake="no")
    city.dispatch()
    assert link(city, second, first) == 200
    closed = city.show(second)
    assert (closed["status"], closed["duplicate_of"]) == ("cancelled", first)
    assert city.show(first)["severity"] == 1
    assert city.sql("SELECT count(*) FROM ambulances WHERE status = 'available'") == [(1,)]
    city.check_rules(beds=3)


def test_the_caller_can_say_it_is_a_different_emergency(
    city: City, signed_in: SignedIn, sql: Sql
) -> None:
    caller = signed_in(Role.CALLER)
    first = city.sos(kind="accident")
    body = {"latitude": LATITUDE, "longitude": LONGITUDE, **CALM}
    key = {"Idempotency-Key": secrets.token_hex(16)}
    own = city.client.post("/api/v1/incidents", json=body, headers=caller | key).json()["id"]
    assert link(city, own, first, caller) == 403
    assert link(city, own, first) == 200
    assert unlink(city, first, caller) == 404  # not theirs
    assert unlink(city, own, caller) == 200
    assert city.show(own)["status"] == "requested"
    city.add_unit("A-1", north=0.001)
    city.add_unit("A-2", north=0.002)
    city.dispatch()
    assert city.show(own)["unit"]


def test_an_ordinary_cancelled_case_stays_closed(city: City) -> None:
    one = city.sos()
    city.client.post(f"/api/v1/incidents/{one}/cancel", headers=city.staff)
    assert unlink(city, one) == 409


def test_a_dismissed_suggestion_does_not_return(city: City, sql: Sql) -> None:
    city.sos(kind="accident", note=BIKE)
    second = city.sos(kind="accident", note=SAME)
    city.dispatch()
    assert unlink(city, second) == 200
    city.dispatch()
    assert sql("SELECT dismissed_at IS NOT NULL FROM duplicate_suggestions") == [(True,)]


def test_what_cannot_be_linked(city: City) -> None:
    city.add_unit("A-1")
    treated = city.sos()
    city.dispatch()
    city.on_the_way("A-1", "arrive")
    other = city.sos()
    assert link(city, treated, other) == 409  # a crew is with this patient
    assert link(city, other, other) == 409
    assert link(city, other, 999_999) == 409
    city.client.post(f"/api/v1/incidents/{other}/cancel", headers=city.staff)
    assert link(city, city.sos(), other) == 409  # nobody is going there


def test_two_people_linking_a_pair_both_ways_cannot_close_both(city: City) -> None:
    for _ in range(8):
        pair = city.sos(), city.sos()

        def close(numbers: tuple[int, int]) -> Any:
            return link(city, *numbers)

        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(close, (pair, pair[::-1])))
        assert sorted(answers) == [200, 409]
        assert sorted(city.show(one)["status"] for one in pair) == ["cancelled", "requested"]
