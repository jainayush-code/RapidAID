"""Arrival times for units on a trip, refreshed in the background.

Kept apart from the picture, so a slow map service makes arrival times older but never
makes the map late.
"""

import asyncio
import time
from dataclasses import dataclass

from app.dispatch.travel import Point, TravelTimes
from app.incidents.domain import TripStatus
from app.tracking.picture import QUIET_AFTER_SECONDS, LivePicture

REFRESH_SECONDS = 10.0
AT_ONCE = 10


@dataclass(frozen=True)
class Eta:
    seconds: float
    leg: tuple[int, Point]  # which unit, going where
    measured: float


def legs(picture: LivePicture) -> dict[int, tuple[int, Point, Point]]:
    """Incident id to (unit id, from, to) for every unit that is driving."""
    units = {unit.id: unit for unit in picture.units}
    hospitals = {hospital.id: hospital for hospital in picture.hospitals}
    found: dict[int, tuple[int, Point, Point]] = {}
    for incident in picture.incidents:
        unit = units.get(incident.unit_id or 0)
        hospital = hospitals.get(incident.hospital_id or 0)
        if unit is None or unit.seen_seconds_ago > QUIET_AFTER_SECONDS:
            continue  # no arrival time is better than one based on an old position
        start = (unit.latitude, unit.longitude)
        if incident.status == TripStatus.ACCEPTED:
            found[incident.id] = (unit.id, start, (incident.latitude, incident.longitude))
        elif incident.status == TripStatus.TO_HOSPITAL and hospital:
            found[incident.id] = (unit.id, start, (hospital.latitude, hospital.longitude))
    return found


class Etas:
    def __init__(self, travel: TravelTimes) -> None:
        self.travel = travel
        self.known: dict[int, Eta] = {}

    def current(self) -> dict[int, float]:
        now = time.monotonic()
        # Count down between measurements.
        return {i: max(0.0, eta.seconds - (now - eta.measured)) for i, eta in self.known.items()}

    async def refresh(self, picture: LivePicture) -> None:
        wanted = legs(picture)
        # Drop finished trips, and times that belong to an earlier leg or another unit.
        self.known = {
            i: eta
            for i, eta in self.known.items()
            if i in wanted and eta.leg == (wanted[i][0], wanted[i][2])
        }
        # Estimates cost nothing, so without a map service they are always fresh.
        age = REFRESH_SECONDS if self.travel.osrm_url else 0
        now = time.monotonic()
        due = [i for i in wanted if i not in self.known or now - self.known[i].measured >= age]
        limit = asyncio.Semaphore(AT_ONCE)

        async def measure(incident_id: int) -> None:
            unit_id, start, end = wanted[incident_id]
            async with limit:
                [seconds] = await self.travel.to_one([start], end)
            self.known[incident_id] = Eta(seconds, (unit_id, end), time.monotonic())

        await asyncio.gather(*(measure(i) for i in due))
