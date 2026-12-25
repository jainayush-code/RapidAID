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


# Ordering by <-> lets PostgreSQL walk the location index instead of sorting every unit.
UNITS = text("""
    WITH free AS (
        SELECT * FROM ambulances WHERE status = 'available' AND last_seen_at >= :seen_since
    ), here AS (
        SELECT ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326)::geography AS point
    )
    SELECT unit.id, unit.registration, unit.equipment, unit.latitude, unit.longitude,
           NOT EXISTS (
               SELECT FROM free other
               WHERE other.id <> unit.id AND ST_DWithin(other.location, unit.location, :area)
           ) AS leaves_area_empty
    FROM free unit, here
    WHERE (NOT :advanced_only OR unit.equipment = 'advanced')
      AND NOT EXISTS (
          SELECT FROM assignments refused
          WHERE refused.incident_id = :incident_id AND refused.ambulance_id = unit.id
            AND (refused.status = 'failed'
                 OR (refused.status = 'rejected'
                     AND NOT (:ask_again AND refused.created_at < now() - interval '1 minute')))
      )
    ORDER BY unit.location <-> here.point
    LIMIT :how_many
""")

HOSPITALS = text("""
    SELECT hospitals.id, latitude, longitude,
           coalesce(CAST(:specialty AS text) = ANY (specialties), true) AS has_specialty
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
