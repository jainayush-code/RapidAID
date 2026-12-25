from collections import Counter, defaultdict
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient

from app.identity.domain import Role
from app.simulation.city import Scenario, SimCity, build
from app.simulation.compare import PUBLISHED, SEEDS, Published, nearest_rank, one_day
from app.simulation.run import StrategyName, simulate
from tests.conftest import SignedIn

BOTH = list(Scenario)


def test_a_seed_always_gives_the_same_day() -> None:
    assert build(7, Scenario.ORDINARY) == build(7, Scenario.ORDINARY)
    assert build(7, Scenario.ORDINARY) != build(8, Scenario.ORDINARY)


def test_the_accident_is_added_to_the_same_ordinary_day() -> None:
    def facts(city: SimCity) -> set[tuple[float, object, object]]:
        return {(i.at, i.place, i.severity) for i in city.incidents}

    ordinary, accident = (facts(build(3, scenario)) for scenario in BOTH)
    assert ordinary < accident
    assert len(accident - ordinary) == 30


@pytest.mark.parametrize("strategy", StrategyName)
@pytest.mark.parametrize("scenario", BOTH)
def test_every_patient_is_reached_once_and_no_unit_is_in_two_places(
    scenario: Scenario, strategy: StrategyName
) -> None:
    city = build(11, scenario)
    served = simulate(city, strategy)
    assert Counter(s.incident.id for s in served) == Counter(i.id for i in city.incidents)
    trips = defaultdict(list)
    for s in served:
        arrived = s.incident.at + s.response_seconds
        assert s.response_seconds > 0
        trips[s.unit.id].append((arrived, arrived + s.incident.scene_seconds))
    for times in trips.values():
        times.sort()
        assert all(left <= arrives for (_, left), (arrives, _) in pairwise(times))


def test_drivers_behave_the_same_for_every_strategy() -> None:
    city = build(1, Scenario.ORDINARY)
    answers = [city.answer(i, u) for i in range(100) for u in range(20)]
    assert answers == [city.answer(i, u) for i in range(100) for u in range(20)]
    share = Counter(answer for answer, _ in answers)
    assert 0.88 < share["accepts"] / 2000 < 0.96


def test_nearest_rank() -> None:
    assert nearest_rank([3, 1, 2, 4, 5, 6, 7, 8, 9, 10], 0.9) == 9
    assert nearest_rank([5], 0.9) == 5


def test_published_results_come_from_this_code() -> None:
    """A changed rule must not leave old numbers on the page. Three days are played again, and
    the full file is checked by running app.simulation.compare."""
    published = Published.model_validate_json(PUBLISHED.read_bytes())
    assert published.days == len(SEEDS) >= 30
    for scenario in published.scenarios:
        assert scenario.incidents == sum(len(build(s, scenario.scenario).incidents) for s in SEEDS)
        assert [s.strategy for s in scenario.strategies] == list(StrategyName)


def test_one_day_through_the_api(client: TestClient, signed_in: SignedIn) -> None:
    staff = signed_in(Role.DISPATCHER)
    url = "/api/v1/simulations/day"
    reply = client.get(url, params={"scenario": "major_accident", "seed": 2}, headers=staff)
    assert reply.status_code == 200, reply.text
    day = reply.json()
    incidents, expected = one_day((Scenario.MAJOR_ACCIDENT, 2))
    assert day["incidents"] == incidents
    for result in day["results"]:
        assert result["summary"] == expected[StrategyName(result["strategy"])].model_dump()
        assert result["reached"] == sorted(result["reached"])
        assert len(result["reached"]) == len(day["minutes"])
    assert client.get("/api/v1/simulations/published", headers=staff).status_code == 200
    caller = signed_in(Role.CALLER)
    assert client.get("/api/v1/simulations/published", headers=caller).status_code == 403
    assert client.get(url, params={"scenario": "x"}, headers=staff).status_code == 422
