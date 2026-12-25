"""The database must refuse bad data even when the application is wrong."""

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.db import Base
from tests.conftest import Sql

TRIP = """INSERT INTO assignments (incident_id, ambulance_id, status, offer_expires_at)
          VALUES (:incident, :unit, :status, now())"""


@pytest.fixture
def booked(sql: Sql) -> dict[str, list[int]]:
    """Two incidents and two units; the first of each are on a trip together."""
    [(user,)] = sql(
        "INSERT INTO users (email, password_hash, role) VALUES ('c@x', '', 'caller') RETURNING id"
    )
    incidents = sql(
        """INSERT INTO incidents (caller_id, idempotency_key, request_digest, severity,
                                  kind, bed_type, latitude, longitude)
           SELECT :user, n, '', 1, 'illness', 'icu', 0, 0
           FROM unnest(ARRAY['a', 'b']) n RETURNING id""",
        user=user,
    )
    units = sql(
        """INSERT INTO ambulances (registration, equipment)
           VALUES ('A-1', 'basic'), ('A-2', 'basic') RETURNING id"""
    )
    ids = {"incident": [i for (i,) in incidents], "unit": [i for (i,) in units]}
    sql(TRIP, incident=ids["incident"][0], unit=ids["unit"][0], status="accepted")
    return ids


def test_a_unit_cannot_have_two_active_trips(sql: Sql, booked: dict[str, list[int]]) -> None:
    second = {"incident": booked["incident"][1], "unit": booked["unit"][0]}
    with pytest.raises(IntegrityError, match="one_active_trip_per_ambulance"):
        sql(TRIP, **second, status="offered")
    sql(TRIP, **second, status="rejected")  # finished trips may pile up


def test_an_incident_cannot_have_two_active_units(sql: Sql, booked: dict[str, list[int]]) -> None:
    with pytest.raises(IntegrityError, match="one_active_unit_per_incident"):
        sql(TRIP, incident=booked["incident"][0], unit=booked["unit"][1], status="offered")


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO bed_inventory SELECT id, 'icu', -1 FROM hospitals",
        "INSERT INTO users (email, password_hash, role) VALUES ('h@x', '', 'hospital')",
        "INSERT INTO users (email, password_hash, role) VALUES ('Capital@x', '', 'caller')",
        "UPDATE ambulances SET status = 'available'",
        "UPDATE incidents SET latitude = 91",
    ],
    ids=["negative beds", "staff without hospital", "capital email", "no driver", "off the map"],
)
def test_impossible_data_is_refused(sql: Sql, booked: dict[str, list[int]], statement: str) -> None:
    sql("INSERT INTO hospitals (name, latitude, longitude) VALUES ('H', 0, 0)")
    with pytest.raises(IntegrityError):
        sql(statement)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
def test_audit_log_cannot_be_changed(sql: Sql, statement: str) -> None:
    sql("INSERT INTO audit_log (action, target) VALUES ('a', 'b')")
    with pytest.raises(DBAPIError, match="append-only"):
        sql(statement)


def test_models_match_the_migrated_tables(sql: Sql) -> None:
    found: dict[str, set[str]] = {}
    for table, column in sql(
        """SELECT table_name, column_name FROM information_schema.columns
           WHERE table_schema = 'public' AND column_name <> 'location'"""
    ):
        found.setdefault(table, set()).add(column)
    for mapper in Base.registry.mappers:
        table = inspect(mapper.class_).local_table
        assert found[table.name] == set(table.columns.keys()), table.name
