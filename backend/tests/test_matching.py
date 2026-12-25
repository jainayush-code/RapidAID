import pytest

from app.dispatch.matching import (
    Candidate,
    NearestFirst,
    PriorityAware,
    Strategy,
    WaitingIncident,
    queue_order,
)
from app.fleet.domain import Equipment
from app.incidents.domain import Severity

BASIC, ADVANCED = Equipment.BASIC, Equipment.ADVANCED


def case(severity: int, waited: float = 0, id: int = 1) -> WaitingIncident:
    return WaitingIncident(id, Severity(severity), waited)


def ids(strategy: Strategy, severity: int, *candidates: Candidate) -> list[int]:
    return [c.ambulance_id for c in strategy.rank(case(severity), candidates)]


@pytest.mark.parametrize(
    ("incidents", "expected"),
    [
        ([case(3, id=1), case(1, id=2), case(2, id=3)], [2, 3, 1]),
        ([case(2, 10, id=1), case(2, 90, id=2)], [2, 1]),
        ([case(2, 10, id=2), case(2, 10, id=1)], [1, 2]),
        ([case(3, 599, id=1), case(2, 0, id=2)], [2, 1]),
        ([case(3, 600, id=1), case(2, 0, id=2)], [1, 2]),
        ([case(4, 600, id=1), case(3, 0, id=2)], [1, 2]),
        ([case(4, 999_999, id=1), case(1, 0, id=2)], [2, 1]),
        ([], []),
    ],
    ids=[
        "severity",
        "longest wait",
        "tie uses id",
        "just before aging",
        "ages up",
        "P4 ages too",
        "nothing ages past P1",
        "empty",
    ],
)
def test_queue_order(incidents: list[WaitingIncident], expected: list[int]) -> None:
    assert [i.id for i in queue_order(incidents)] == expected


def test_nearest_first_looks_only_at_time() -> None:
    far = Candidate(1, ADVANCED, 300)
    near = Candidate(2, BASIC, 100, leaves_area_empty=True)
    tied = Candidate(0, BASIC, 300)
    assert ids(NearestFirst(), 1, far, near, tied) == [2, 0, 1]


def test_p1_prefers_an_advanced_unit_that_is_close_enough() -> None:
    basic, slow, fast = (
        Candidate(1, BASIC, 60),
        Candidate(2, ADVANCED, 900),
        Candidate(3, ADVANCED, 400, leaves_area_empty=True),
    )
    assert ids(PriorityAware(), 1, basic, slow, fast) == [3, 2, 1]


def test_p1_takes_the_fastest_unit_when_advanced_is_too_far() -> None:
    basic, far = Candidate(1, BASIC, 300), Candidate(2, ADVANCED, 901)
    assert ids(PriorityAware(), 1, far, basic) == [1, 2]


def test_advanced_units_are_saved_from_minor_cases() -> None:
    advanced, basic = Candidate(1, ADVANCED, 100), Candidate(2, BASIC, 350)
    assert ids(PriorityAware(), 3, advanced, basic) == [2, 1]
    assert ids(PriorityAware(), 4, advanced, basic) == [2, 1]
    assert ids(PriorityAware(), 2, advanced, basic) == [1, 2]


def test_a_minor_case_still_gets_the_only_unit() -> None:
    assert ids(PriorityAware(), 4, Candidate(1, ADVANCED, 5000, leaves_area_empty=True)) == [1]


def test_keeping_an_area_covered_is_worth_a_short_delay() -> None:
    last_one, spare = Candidate(1, BASIC, 100, leaves_area_empty=True), Candidate(2, BASIC, 250)
    much_later = Candidate(3, BASIC, 281)
    assert ids(PriorityAware(), 2, last_one, spare, much_later) == [2, 1, 3]


def test_ranking_does_not_change_its_input() -> None:
    candidates = [Candidate(2, BASIC, 200), Candidate(1, BASIC, 100)]
    PriorityAware().rank(case(2), candidates)
    assert [c.ambulance_id for c in candidates] == [2, 1]
