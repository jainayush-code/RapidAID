"""When a trip goes wrong: breakdowns, reassignment and alerts for the dispatcher."""

import pytest

from app.identity.domain import Role
from tests.city import LATITUDE, City
from tests.conftest import SignedIn

INCIDENTS = "/api/v1/incidents"


def test_breakdown_on_the_way_sends_another_unit(city: City) -> None:
    city.add_unit("first", north=0.01)
    city.add_unit("second", north=0.05)
    city.add_hospital("H", beds=1)
    incident = city.sos()
    city.dispatch()
    city.on_the_way("first")
    assert city.break_down("first", north=0.02) == 204
    assert city.open_alerts() == ["breakdown"]
    assert city.show(incident)["replacing"] is True
    assert city.trip("first") is None

    city.dispatch()
    after = city.show(incident)
    assert (after["status"], after["unit"], after["hospital"]) == ("offered", "second", "H")
    assert after["latitude"] == LATITUDE  # the patient never left
    assert city.sql("SELECT status FROM ambulances WHERE registration = 'first'") == [("offline",)]
    city.on_the_way("second")
    city.dispatch()
    assert city.open_alerts() == []
    city.check_rules(beds=1)


def test_only_a_dispatcher_can_close_a_case_with_the_patient_aboard(
    city: City, signed_in: SignedIn
) -> None:
    city.add_unit("A-1")
    city.add_hospital("H", beds=1)
    caller = signed_in(Role.CALLER)
    city.staff, dispatcher = caller, city.staff
    incident = city.sos()
    city.dispatch()
    city.on_the_way("A-1", "arrive", "depart")
    assert city.break_down("A-1") == 204
    url = f"{INCIDENTS}/{incident}/cancel"
    assert city.client.post(url, headers=caller).status_code == 409
    assert city.client.post(url, headers=dispatcher).status_code == 200
    city.dispatch()
    assert city.open_alerts() == []
    city.check_rules(beds=1)


def test_breakdown_with_the_patient_aboard(city: City) -> None:
    city.add_unit("first")
    city.add_hospital("H", beds=1)
    incident = city.sos()
    city.dispatch()
    city.on_the_way("first", "arrive", "depart")
    assert city.break_down("first", north=0.03) == 204
    city.add_unit("second", north=0.05)
    city.dispatch()

    moved = city.show(incident)
    assert moved["latitude"] == pytest.approx(LATITUDE + 0.03)  # help goes to the stopped unit
    assert moved["patient_aboard"] is True
    trip = city.trip("second")
    assert trip and trip["patient_aboard"] is True

    # The second one fails too, before reaching them: the patient is still where they were.
    city.on_the_way("second")
    assert city.break_down("second", north=0.04) == 204
    assert city.show(incident)["latitude"] == pytest.approx(LATITUDE + 0.03)
    city.add_unit("third")
    city.dispatch()
    city.on_the_way("third", "arrive", "depart", "complete")
    assert city.show(incident)["status"] == "completed"
    assert city.sql("SELECT status, count(*) FROM bed_holds GROUP BY 1") == [("used", 1)]
    city.check_rules(beds=1)


def test_breakdown_needs_an_accepted_trip(city: City) -> None:
    city.add_unit("A-1")
    city.sos()
    city.dispatch()
    assert city.break_down("A-1", north=0.09) == 409
    assert city.sql("SELECT latitude FROM ambulances") == [(LATITUDE,)]  # nothing half done


def test_dispatcher_replaces_a_unit(city: City) -> None:
    city.add_unit("stuck", north=0.01)
    incident = city.sos()
    assert city.reassign(incident) == 409  # no unit to replace yet
    city.dispatch()
    city.on_the_way("stuck")
    assert city.reassign(incident, reason="") == 422
    assert city.reassign(incident) == 200
    city.dispatch()
    # It is free for others, but must not be sent straight back to the same patient.
    assert city.show(incident)["status"] == "requested"
    assert city.sql("SELECT status FROM ambulances") == [("available",)]
    other = city.sos()
    city.dispatch()
    assert city.show(other)["unit"] == "stuck"
    assert ("incident.reassigned", f"incident {incident}: driver not moving") in city.sql(
        "SELECT action, target FROM audit_log"
    )
    url = f"{INCIDENTS}/{incident}/reassign"
    driver = city.drivers["stuck"]
    assert city.client.post(url, json={"reason": "why not"}, headers=driver).status_code == 403


def test_p1_without_an_answer_alerts_once_until_accepted(city: City) -> None:
    incident = city.sos(breathing="no")
    city.sos()  # a P3 in the same position is not an alert yet
    city.dispatch()
    assert city.open_alerts() == []
    city.sql("UPDATE incidents SET waiting_since = now() - interval '61 s'")
    city.dispatch()
    city.dispatch()
    assert city.sql("SELECT incident_id, kind FROM alerts") == [(incident, "p1_not_accepted")]
    city.add_unit("A-1")
    city.dispatch()
    assert city.open_alerts() == ["p1_not_accepted"]  # offered is not yet accepted
    city.on_the_way("A-1")
    city.dispatch()
    assert city.open_alerts() == []


def test_no_unit_alerts_and_asks_again(city: City) -> None:
    city.add_unit("A-1")
    incident = city.sos()
    city.dispatch()
    assert city.act("A-1", "reject") == 204
    city.dispatch()
    assert city.show(incident)["status"] == "requested"
    city.sql("UPDATE incidents SET waiting_since = now() - interval '121 s'")
    city.dispatch()
    assert city.open_alerts() == ["no_unit"]
    assert city.show(incident)["status"] == "requested"  # the driver said no seconds ago
    city.sql("UPDATE assignments SET created_at = now() - interval '61 s'")
    city.dispatch()
    assert city.show(incident)["unit"] == "A-1"


def test_lost_signal_alerts_and_can_be_acknowledged(city: City) -> None:
    city.add_unit("A-1")
    city.sos()
    city.dispatch()
    city.on_the_way("A-1")
    city.sql("UPDATE ambulances SET last_seen_at = now() - interval '61 s'")
    city.dispatch()
    assert city.open_alerts() == ["signal_lost"]
    [(alert,)] = city.sql("SELECT id FROM alerts")
    url = f"/api/v1/alerts/{alert}/acknowledge"
    assert city.client.post(url, headers=city.drivers["A-1"]).status_code == 403
    assert city.client.post(url, headers=city.staff).status_code == 204
    city.sql("UPDATE ambulances SET last_seen_at = now()")
    city.dispatch()
    assert city.open_alerts() == []
    assert city.client.post(url, headers=city.staff).status_code == 404


def test_units_silent_for_five_minutes_go_offline(city: City) -> None:
    city.add_unit("gone")
    city.add_unit("quiet")
    city.sql(
        """UPDATE ambulances SET last_seen_at = now() - CASE registration
           WHEN 'gone' THEN interval '6 min' ELSE interval '1 min' END"""
    )
    city.dispatch()
    assert dict(city.sql("SELECT registration, status FROM ambulances")) == {
        "gone": "offline",
        "quiet": "available",
    }


def test_decision_lists_what_was_passed_over(city: City) -> None:
    city.add_unit("basic", north=0.001)
    city.add_unit("advanced", north=0.02, equipment="advanced")
    city.add_unit("distant", north=0.09, equipment="advanced")
    incident = city.sos(awake="no")
    city.dispatch()
    url = f"{INCIDENTS}/{incident}/decisions"
    [decision] = city.client.get(url, headers=city.staff).json()
    assert decision["outcome"] == "offered"
    assert {c["unit"]: c["note"] for c in decision["considered"]} == {
        "basic": "Basic equipment",
        "advanced": "Chosen",
        "distant": "More than 15 minutes away",
    }
