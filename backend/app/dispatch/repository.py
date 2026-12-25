"""Reads used to choose a unit and a hospital. Nothing here takes a lock."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.dispatch.travel import Point
from app.incidents.domain import Severity
from app.incidents.models import Incident

NEAREST_UNITS = 10
NEAREST_ADVANCED = 5
NEAREST_HOSPITALS = 10
AREA_METRES = 3000


@dataclass(frozen=True)
class NearbyUnit:
    id: int
    registration: str
    equipment: str
    latitude: float
    longitude: float
    leaves_area_empty: bool


@dataclass(frozen=True)
class NearbyHospital:
    id: int
    latitude: float
    longitude: float
    has_specialty: bool
    free_beds: int


# Two steps, and each must be able to use the index of available units. Ordering by <-> walks
# that index outwards from the patient and stops after `how_many`. Only for those few units is
# the area around them searched. Naming the free units once in a shared WITH looks tidier, but
# PostgreSQL then copies all of them first and has no index on the copy: 100 times slower.
UNITS = text("""
    WITH near AS MATERIALIZED (
        SELECT id, registration, equipment, latitude, longitude, location,
               location <-> CAST(ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)
                                 AS geography) AS metres
        FROM ambulances unit
        WHERE status = 'available' AND last_seen_at >= :seen_since
          AND (NOT :advanced_only OR equipment = 'advanced')
          AND NOT EXISTS (
              SELECT FROM assignments refused
              WHERE refused.incident_id = :incident_id AND refused.ambulance_id = unit.id
                AND (refused.status = 'failed'
                     OR (refused.status = 'rejected'
                         AND NOT (:ask_again AND refused.created_at < now() - interval '1 minute')))
          )
        ORDER BY location <-> CAST(ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)
                                   AS geography)
        LIMIT :how_many
    )
    SELECT id, registration, equipment, latitude, longitude,
           NOT EXISTS (
               SELECT FROM ambulances other
               WHERE other.status = 'available' AND other.last_seen_at >= :seen_since
                 AND other.id <> near.id AND ST_DWithin(other.location, near.location, :area)
           ) AS leaves_area_empty
    FROM near ORDER BY metres
""")


@dataclass(frozen=True)
class DivertibleUnit:
    id: int
    registration: str
    equipment: str
    latitude: float
    longitude: float
    incident_id: int
    severity: int
    diverted: bool
    patient_latitude: float
    patient_longitude: float


# Units driving to a minor case. There are never many, and only a P1 asks for them.
DIVERTIBLE = text("""
    SELECT unit.id, registration, equipment, unit.latitude, unit.longitude,
           trip.id, trip.severity, trip.diverted, trip.latitude, trip.longitude
    FROM incidents trip
    JOIN assignments ON incident_id = trip.id AND assignments.status = 'accepted'
    JOIN ambulances unit ON unit.id = ambulance_id
    WHERE trip.status = 'accepted' AND trip.severity >= 3 AND NOT trip.diverted
      AND NOT trip.patient_aboard AND unit.last_seen_at >= :seen_since
      AND NOT EXISTS (
          SELECT FROM assignments refused
          WHERE refused.incident_id = :incident_id AND refused.ambulance_id = unit.id
            AND refused.status IN ('failed', 'rejected', 'expired')
      )
    ORDER BY unit.location <-> CAST(ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)
                                    AS geography)
    LIMIT :how_many
""")

HOSPITALS = text("""
    SELECT hospitals.id, latitude, longitude,
           coalesce(CAST(:specialty AS text) = ANY (specialties), true) AS has_specialty,
           available
    FROM hospitals JOIN bed_inventory ON hospital_id = hospitals.id
    WHERE bed_type = :bed_type AND available > 0
    ORDER BY has_specialty DESC,
             location <-> ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)::geography
    LIMIT :how_many
""")


async def nearby_units(
    session: AsyncSession,
    incident: Incident,
    seen_since: datetime,
    ask_again: bool = False,
    at_least: int = 0,
) -> list[NearbyUnit]:
    """`ask_again` includes drivers who said no at least a minute ago. `at_least` widens the
    search when many cases will share the result."""
    values = {
        "incident_id": incident.id,
        "latitude": incident.latitude,
        "longitude": incident.longitude,
        "seen_since": seen_since,
        "area": AREA_METRES,
        "ask_again": ask_again,
    }
    searches = [(False, max(NEAREST_UNITS, at_least))]
    if incident.severity == Severity.P1:
        # Ten basic units nearby must not hide an advanced one a little further away.
        searches.append((True, NEAREST_ADVANCED))
    found: dict[int, NearbyUnit] = {}
    for advanced_only, how_many in searches:
        rows = await session.execute(
            UNITS, values | {"advanced_only": advanced_only, "how_many": how_many}
        )
        found |= {row.id: NearbyUnit(*row) for row in rows}
    return list(found.values())


async def nearby_hospitals(
    session: AsyncSession, bed_type: str, specialty: str | None, near: Point
) -> list[NearbyHospital]:
    rows = await session.execute(
        HOSPITALS,
        {
            "bed_type": bed_type,
            "specialty": specialty,
            "latitude": near[0],
            "longitude": near[1],
            "how_many": NEAREST_HOSPITALS,
        },
    )
    return [NearbyHospital(*row) for row in rows]


async def divertible_units(
    session: AsyncSession, incident: Incident, seen_since: datetime
) -> list[DivertibleUnit]:
    rows = await session.execute(
        DIVERTIBLE,
        {
            "incident_id": incident.id,
            "latitude": incident.latitude,
            "longitude": incident.longitude,
            "seen_since": seen_since,
            "how_many": NEAREST_UNITS,
        },
    )
    return [DivertibleUnit(*row) for row in rows]
