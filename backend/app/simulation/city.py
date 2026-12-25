"""An invented city and one day in it, made from a seed.

The same seed always gives the same units, incidents and driver behaviour, whichever
strategy is used. So a difference in the results comes from the strategy, not from luck.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.dispatch.travel import Point, estimate
from app.fleet.domain import Equipment
from app.incidents.domain import (
    Answer,
    Kind,
    Severity,
    specialty_needed,
    triage,
)

HOUR = 3600.0
DAY = 24 * HOUR
CENTRE = (26.91, 75.79)
HALF_WIDTH = 0.08  # degrees: the city is about 18 by 16 km
UNITS = 20
ADVANCED_EVERY = 3

# Every number below is an assumption, chosen to be plausible. None comes from a real city.
QUIET_PER_HOUR, NORMAL_PER_HOUR, RUSH_PER_HOUR = 3.0, 6.0, 10.0
RUSH_SLOWER = 1.5  # travel takes this many times longer in the rush hours
BUSY_PLACES = 3
IN_BUSY_PLACE = 0.6
KINDS = {
    Kind.ILLNESS: 0.40,
    Kind.INJURY: 0.20,
    Kind.ACCIDENT: 0.15,
    Kind.CHEST_PAIN: 0.15,
    Kind.TRANSFER: 0.10,
}
NOT_AWAKE_OR_BREATHING = 0.10
BLEEDING = 0.10
REFUSES, SILENT = 0.05, 0.03
ANSWER_SECONDS = (5.0, 25.0)
SCENE_SECONDS = (8 * 60.0, 25 * 60.0)
HANDOVER_SECONDS = (10 * 60.0, 25 * 60.0)
ACCIDENT_AT = 18 * HOUR
ACCIDENT_PATIENTS = 30
ACCIDENT_SECONDS = 10 * 60.0
ACCIDENT_SPREAD = 0.004  # degrees, about 400 m


class Scenario(StrEnum):
    ORDINARY = "ordinary_day"
    MAJOR_ACCIDENT = "major_accident"


@dataclass(frozen=True)
class SimIncident:
    id: int
    at: float  # seconds since midnight
    place: Point
    severity: Severity
    kind: Kind
    scene_seconds: float
    handover_seconds: float


@dataclass(frozen=True)
class SimUnit:
    id: int
    base: Point
    equipment: Equipment


@dataclass(frozen=True)
class SimHospital:
    place: Point
    specialties: tuple[str, ...]


@dataclass(frozen=True)
class SimCity:
    seed: int
    units: tuple[SimUnit, ...]
    hospitals: tuple[SimHospital, ...]
    incidents: tuple[SimIncident, ...]

    def answer(self, incident_id: int, unit_id: int) -> tuple[str, float]:
        """What this driver does with this offer, and after how many seconds. It does not
        depend on when the offer is made, so every strategy meets the same drivers."""
        draw = random.Random(f"{self.seed}:{incident_id}:{unit_id}")  # noqa: S311
        chance = draw.random()
        seconds = draw.uniform(*ANSWER_SECONDS)
        if chance < SILENT:
            return "silent", seconds
        return ("refuses" if chance < SILENT + REFUSES else "accepts"), seconds

    def hospital_for(self, incident: SimIncident) -> Point:
        wanted = specialty_needed(incident.kind)
        return min(
            self.hospitals,
            key=lambda h: (
                wanted is not None and wanted not in h.specialties,
                estimate(incident.place, h.place),
            ),
        ).place


def is_rush(seconds: float) -> bool:
    hour = seconds % DAY / HOUR
    return 8 <= hour < 11 or 17 <= hour < 20


def per_hour(seconds: float) -> float:
    if is_rush(seconds):
        return RUSH_PER_HOUR
    return NORMAL_PER_HOUR if 7 <= seconds % DAY / HOUR < 23 else QUIET_PER_HOUR


def travel_seconds(start: Point, end: Point, at: float) -> float:
    return estimate(start, end) * (RUSH_SLOWER if is_rush(at) else 1.0)


def build(seed: int, scenario: Scenario) -> SimCity:
    # Separate streams, so adding the accident leaves the rest of the day unchanged.
    city, day, accident = (
        random.Random(f"{seed}:{part}")  # noqa: S311 - repeatable on purpose
        for part in ("city", "day", "accident")
    )

    def anywhere(draw: random.Random) -> Point:
        return (
            CENTRE[0] + draw.uniform(-HALF_WIDTH, HALF_WIDTH),
            CENTRE[1] + draw.uniform(-HALF_WIDTH, HALF_WIDTH),
        )

    def near(draw: random.Random, middle: Point, spread: float) -> Point:
        return draw.gauss(middle[0], spread), draw.gauss(middle[1], spread)

    units = tuple(
        SimUnit(
            n, anywhere(city), Equipment.ADVANCED if n % ADVANCED_EVERY == 0 else Equipment.BASIC
        )
        for n in range(1, UNITS + 1)
    )
    hospitals = tuple(
        SimHospital(anywhere(city), specialties)
        for specialties in (("cardiac", "trauma"), ("trauma",), ("cardiac",), ())
    )
    busy = [anywhere(city) for _ in range(BUSY_PLACES)]

    found: list[tuple[float, Point, Kind, Severity, float, float]] = []

    def add(draw: random.Random, at: float, place: Point, kind: Kind) -> None:
        def answer(chance: float) -> Answer:
            return Answer.YES if draw.random() < chance else Answer.NO

        awake = answer(1 - NOT_AWAKE_OR_BREATHING)
        severity = triage(awake, Answer.YES, answer(BLEEDING), kind)  # the real rules
        found.append(
            (
                at,
                place,
                kind,
                severity,
                draw.uniform(*SCENE_SECONDS),
                draw.uniform(*HANDOVER_SECONDS),
            )
        )

    # Random arrivals at the highest rate, keeping each with the chance its hour deserves.
    at = 0.0
    while (at := at + day.expovariate(RUSH_PER_HOUR / HOUR)) < DAY:
        if day.random() < per_hour(at) / RUSH_PER_HOUR:
            crowded = day.random() < IN_BUSY_PLACE
            place = near(day, day.choice(busy), 0.012) if crowded else anywhere(day)
            add(day, at, place, day.choices(list(KINDS), list(KINDS.values()))[0])
    if scenario == Scenario.MAJOR_ACCIDENT:
        middle = anywhere(accident)
        for _ in range(ACCIDENT_PATIENTS):
            at = ACCIDENT_AT + accident.uniform(0, ACCIDENT_SECONDS)
            add(accident, at, near(accident, middle, ACCIDENT_SPREAD), Kind.ACCIDENT)
    found.sort(key=lambda row: row[0])
    incidents = tuple(
        SimIncident(n, at, place, severity, kind, scene, handover)
        for n, (at, place, kind, severity, scene, handover) in enumerate(found, 1)
    )
    return SimCity(seed, units, hospitals, incidents)


Travel = Callable[[Point, Point, float], float]
