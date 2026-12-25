"""A small city for booking tests, and the rules that must hold whatever happens."""

import secrets
from typing import Any

from fastapi.testclient import TestClient

from app.dispatch.booking import Booker
from app.dispatch.matching import PriorityAware
from app.dispatch.travel import TravelTimes
from app.dispatch.worker import Dispatcher
from app.identity.domain import Role
from tests.conftest import Headers, SignedIn, Sql

LATITUDE, LONGITUDE = 26.91, 75.79
CALM = {"awake": "yes", "breathing": "yes", "bleeding": "no", "kind": "illness"}


class City:
    def __init__(self, client: TestClient, signed_in: SignedIn, sql: Sql) -> None:
        self.client, self.signed_in, self.sql = client, signed_in, sql
        self.staff = signed_in(Role.DISPATCHER)
        self.drivers: dict[str, Headers] = {}
        state = client.app.state  # type: ignore[attr-defined]
        self.booker = Booker(
            state.sessions, TravelTimes(None), PriorityAware(), state.settings, state.live
        )
        self.dispatcher = Dispatcher(self.booker)

    def call(self, function: Any, *args: Any) -> Any:
        assert self.client.portal
        return self.client.portal.call(function, *args)

    def dispatch(self) -> None:
        self.call(self.dispatcher.run_once)

    def add_unit(self, name: str, north: float = 0, equipment: str = "basic") -> None:
        """`north` is how far from the patients the unit is, in degrees (0.01 is 1.1 km)."""
        self.drivers[name] = self.signed_in(Role.DRIVER)
        self.sql(
            """INSERT INTO ambulances (registration, equipment, status, driver_id, latitude,
                                       longitude, last_seen_at)
               SELECT :name, :equipment, 'available', max(id), :latitude, :longitude, now()
               FROM users""",
            name=name,
            equipment=equipment,
            latitude=LATITUDE + north,
            longitude=LONGITUDE,
        )

    def add_hospital(
        self, name: str, beds: int, north: float = 0, bed: str = "general", specialty: str = ""
    ) -> int:
        [(hospital_id,)] = self.sql(
            """INSERT INTO hospitals (name, latitude, longitude, specialties)
               VALUES (:name, :latitude, :longitude, string_to_array(:specialty, ','))
               RETURNING id""",
            name=name,
            latitude=LATITUDE + north,
            longitude=LONGITUDE,
            specialty=specialty,
        )
        self.sql(
            "INSERT INTO bed_inventory VALUES (:id, :bed, :beds)",
            id=hospital_id,
            bed=bed,
            beds=beds,
        )
        return int(hospital_id)

    def sos(self, **changes: str) -> int:
        response = self.client.post(
            "/api/v1/incidents",
            json={"latitude": LATITUDE, "longitude": LONGITUDE, **CALM, **changes},
            headers=self.staff | {"Idempotency-Key": secrets.token_hex(16)},
        )
        assert response.status_code == 202, response.text
        return int(response.json()["id"])

    def show(self, incident_id: int) -> dict[str, Any]:
        url = f"/api/v1/incidents/{incident_id}"
        found: dict[str, Any] = self.client.get(url, headers=self.staff).json()
        return found

    def trip(self, name: str) -> dict[str, Any] | None:
        found: dict[str, Any] | None = self.client.get(
            "/api/v1/trips/current", headers=self.drivers[name]
        ).json()
        return found

    def act(self, name: str, action: str, trip_id: int | None = None) -> int:
        """accept, reject, arrive, depart or complete. Returns the status code."""
        if trip_id is None:
            trip = self.trip(name)
            assert trip is not None
            trip_id = trip["id"]
        body = None if action in ("accept", "reject") else {"step": action}
        path = action if body is None else "advance"
        return self.client.post(
            f"/api/v1/trips/{trip_id}/{path}", json=body, headers=self.drivers[name]
        ).status_code

    def break_down(self, name: str, north: float = 0, trip_id: int | None = None) -> int:
        trip = self.trip(name)
        trip_id = trip_id or (trip or {}).get("id")
        place = {"latitude": LATITUDE + north, "longitude": LONGITUDE}
        return self.client.post(
            f"/api/v1/trips/{trip_id}/breakdown", json=place, headers=self.drivers[name]
        ).status_code

    def reassign(self, incident_id: int, reason: str = "driver not moving") -> int:
        return self.client.post(
            f"/api/v1/incidents/{incident_id}/reassign", json={"reason": reason}, headers=self.staff
        ).status_code

    def open_alerts(self) -> list[str]:
        rows = self.sql("SELECT kind FROM alerts WHERE resolved_at IS NULL ORDER BY kind")
        return [kind for (kind,) in rows]

    def on_the_way(self, name: str, *steps: str) -> None:
        for step in ("accept", *steps):
            assert self.act(name, step) == 200

    def check_rules(self, beds: int) -> None:
        """Nothing double booked, nothing lost and nothing stuck."""
        active = "status IN ('offered', 'accepted')"
        assert not self.sql(
            f"""SELECT ambulance_id FROM assignments WHERE {active}
                GROUP BY ambulance_id HAVING count(*) > 1"""  # noqa: S608
        )
        assert not self.sql(
            f"""SELECT registration FROM ambulances unit WHERE (status = 'busy') <>
                EXISTS (SELECT FROM assignments WHERE ambulance_id = unit.id AND {active})"""  # noqa: S608
        )
        assert not self.sql(
            f"""SELECT id FROM incidents trip
                WHERE (status IN ('offered', 'accepted', 'at_pickup', 'to_hospital')) <>
                EXISTS (SELECT FROM assignments WHERE incident_id = trip.id AND {active})"""  # noqa: S608
        )
        assert not self.sql(
            """SELECT trip.id FROM incidents trip JOIN bed_holds hold ON incident_id = trip.id
               WHERE hold.status = 'held' AND trip.status IN ('completed', 'cancelled')"""
        )
        # An error postpones a case. The final guards would hide it, so look for it here.
        assert not self.sql("SELECT id FROM incidents WHERE next_attempt_at > created_at")
        [(free,)] = self.sql("SELECT coalesce(sum(available), 0) FROM bed_inventory")
        [(taken,)] = self.sql("SELECT count(*) FROM bed_holds WHERE status IN ('held', 'used')")
        assert free + taken == beds
