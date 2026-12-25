"""Which incident goes first, and which ambulance suits it best.

Plain functions over plain data: no database, no web, no clock. That makes every rule
easy to test, and lets the simulator compare strategies later.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.fleet.domain import Equipment
from app.incidents.domain import Severity

AGING_STEP_SECONDS = 600
P1_ADVANCED_LIMIT_SECONDS = 900
EQUIPMENT_PENALTY_SECONDS = 300
COVERAGE_PENALTY_SECONDS = 180


@dataclass(frozen=True)
class WaitingIncident:
    id: int
    severity: Severity
    waited_seconds: float


@dataclass(frozen=True)
class Candidate:
    ambulance_id: int
    equipment: Equipment
    travel_seconds: float
    leaves_area_empty: bool = False


class Strategy(Protocol):
    name: str

    def rank(self, incident: WaitingIncident, candidates: Sequence[Candidate]) -> list[Candidate]:
        """Best first. The rest are kept in order, to try if the best one is taken."""
        ...


def suits_p1(candidate: Candidate) -> bool:
    return (
        candidate.equipment == Equipment.ADVANCED
        and candidate.travel_seconds <= P1_ADVANCED_LIMIT_SECONDS
    )


def cost(incident: WaitingIncident, candidate: Candidate) -> float:
    total = candidate.travel_seconds
    if candidate.equipment == Equipment.ADVANCED and incident.severity >= Severity.P3:
        total += EQUIPMENT_PENALTY_SECONDS
    if candidate.leaves_area_empty:
        total += COVERAGE_PENALTY_SECONDS
    return total


def why_not(incident: WaitingIncident, chosen: Candidate, other: Candidate) -> str:
    """Why this other unit was passed over."""
    if incident.severity == Severity.P1 and suits_p1(chosen) and not suits_p1(other):
        if other.equipment == Equipment.BASIC:
            return "Basic equipment"
        return "More than 15 minutes away"
    if other.travel_seconds >= chosen.travel_seconds:
        return "Slower"
    if other.equipment == Equipment.ADVANCED and incident.severity >= Severity.P3:
        return "Kept free for serious cases"
    return "Last free unit in its area"


def explain(
    incident: WaitingIncident, chosen: Candidate, candidates: Sequence[Candidate]
) -> list[str]:
    """Why this unit, in words a dispatcher can check."""
    reasons = [f"About {max(1, round(chosen.travel_seconds / 60))} min away"]
    if incident.severity == Severity.P1:
        reasons.append(
            "Advanced unit, close enough for a P1"
            if suits_p1(chosen)
            else "No advanced unit was free within 15 minutes, so the fastest unit goes"
        )
    faster = [c for c in candidates if c.travel_seconds < chosen.travel_seconds]
    saved = sum(c.equipment == Equipment.ADVANCED for c in faster)
    covering = sum(c.leaves_area_empty for c in faster)
    if faster:
        reasons.append(f"{len(faster)} faster unit(s) were passed over")
    if saved and incident.severity >= Severity.P3:
        reasons.append(f"{saved} of them kept free for serious cases")
    if covering and incident.severity != Severity.P1:
        reasons.append(f"{covering} of them the last free unit in its area")
    return reasons


def queue_order(incidents: Sequence[WaitingIncident]) -> list[WaitingIncident]:
    """Who gets served first.

    1. Lower severity number first.
    2. P3 and P4 rise one level for every full AGING_STEP_SECONDS waited, but never above P2.
    3. At the same level, whoever has waited longest. Then the lower ID.
    """

    def key(incident: WaitingIncident) -> tuple[int, float, int]:
        level = int(incident.severity)
        if level > Severity.P2:
            steps = int(incident.waited_seconds // AGING_STEP_SECONDS)
            level = max(Severity.P2, level - steps)
        return level, -incident.waited_seconds, incident.id

    return sorted(incidents, key=key)


class NearestFirst:
    """The baseline: shortest travel time, then the lower ambulance ID."""

    name = "nearest_first"

    def rank(self, incident: WaitingIncident, candidates: Sequence[Candidate]) -> list[Candidate]:
        return sorted(candidates, key=lambda c: (c.travel_seconds, c.ambulance_id))


class PriorityAware:
    """P1: advanced units within P1_ADVANCED_LIMIT_SECONDS come first, by travel time.
    Then everyone else, by travel time. No penalties: only speed matters.

    P2 to P4: lowest cost first, where cost is travel time
    + EQUIPMENT_PENALTY_SECONDS if an advanced unit would go to a P3 or P4
    + COVERAGE_PENALTY_SECONDS if it leaves its area with no free unit.

    Equal cost: the lower ambulance ID, so the same input always gives the same answer.
    """

    name = "priority_aware"

    def rank(self, incident: WaitingIncident, candidates: Sequence[Candidate]) -> list[Candidate]:
        def key(candidate: Candidate) -> tuple[bool, float, int]:
            if incident.severity == Severity.P1:
                return not suits_p1(candidate), candidate.travel_seconds, candidate.ambulance_id
            return False, cost(incident, candidate), candidate.ambulance_id

        return sorted(candidates, key=key)
