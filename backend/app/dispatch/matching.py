"""Which incident goes first, and which ambulance suits it best.

Plain functions over plain data: no database, no web, no clock. That makes every rule
easy to test, and lets the simulator compare strategies later.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Protocol

import numpy as np
from scipy.optimize import linear_sum_assignment

from app.fleet.domain import Equipment
from app.incidents.domain import Severity

AGING_STEP_SECONDS = 600
P1_ADVANCED_LIMIT_SECONDS = 900
# Tuned with the city simulator, on other seeds than the published results use.
EQUIPMENT_PENALTY_SECONDS = 300
COVERAGE_PENALTY_SECONDS = 60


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


def urgency(incident: WaitingIncident) -> int:
    """Severity, except that P3 and P4 rise one level for every full AGING_STEP_SECONDS
    waited, but never above P2."""
    level = int(incident.severity)
    if level > Severity.P2:
        steps = int(incident.waited_seconds // AGING_STEP_SECONDS)
        level = max(Severity.P2, level - steps)
    return level


def queue_order(incidents: Sequence[WaitingIncident]) -> list[WaitingIncident]:
    """Who gets served first: most urgent, then longest wait, then the lower ID."""
    return sorted(incidents, key=lambda i: (urgency(i), -i.waited_seconds, i.id))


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


def one_by_one(
    strategy: Strategy,
    incidents: Sequence[WaitingIncident],
    candidates: Mapping[int, Sequence[Candidate]],
) -> dict[int, Candidate]:
    """Serve the queue in strict order: each case takes its best unit that is still left."""
    chosen: dict[int, Candidate] = {}
    used: set[int] = set()
    for incident in queue_order(incidents):
        left = [c for c in candidates[incident.id] if c.ambulance_id not in used]
        if left:
            chosen[incident.id] = best = strategy.rank(incident, left)[0]
            used.add(best.ambulance_id)
    return chosen


DIVERT_SAVING_SECONDS = 300
ALMOST_THERE_SECONDS = 120


@dataclass(frozen=True)
class OnTheWay:
    """A unit driving to a patient whom it has not reached yet."""

    candidate: Candidate  # with the travel time to the new, urgent case
    severity: Severity  # of the case it is driving to
    seconds_left: float
    diverted_before: bool  # that patient has already lost a unit this way


def worth_diverting(
    incident: WaitingIncident, best_free: Candidate | None, on_the_way: Sequence[OnTheWay]
) -> OnTheWay | None:
    """A unit to take from a minor case for this P1, or None.

    Only for a P1, only from a P3 or P4, never from a unit that is almost there, and never
    twice from the same patient. It must save at least DIVERT_SAVING_SECONDS against the best
    free unit. If that one is advanced and close, only another advanced unit may replace it.
    """
    if incident.severity != Severity.P1:
        return None
    limit = float("inf") if best_free is None else best_free.travel_seconds - DIVERT_SAVING_SECONDS
    advanced_only = best_free is not None and suits_p1(best_free)
    fitting = [
        unit
        for unit in on_the_way
        if unit.severity >= Severity.P3
        and unit.seconds_left > ALMOST_THERE_SECONDS
        and not unit.diverted_before
        and unit.candidate.travel_seconds <= limit
        and (suits_p1(unit.candidate) or not advanced_only)
    ]
    return min(
        fitting,
        key=lambda u: (
            not suits_p1(u.candidate),
            u.candidate.travel_seconds,
            u.candidate.ambulance_id,
        ),
        default=None,
    )


NOT_SUITED = 100_000.0  # more than any travel time, so suitable units are used up first
IMPOSSIBLE = 1e9


class BatchOptimal:
    """For surges: match a whole queue at once instead of one case after another.

    One urgency level at a time, so no P1 is ever delayed to help several minor cases. Within
    a level the total cost is the lowest possible.

    With more cases than units, the lowest total alone would always leave out whoever is
    furthest away. So each second already waited counts like a second of travel saved. When
    every case gets a unit this changes nothing, because it is the same for all its units.
    """

    name = "batch_optimal"

    def match(
        self, incidents: Sequence[WaitingIncident], candidates: Mapping[int, Sequence[Candidate]]
    ) -> dict[int, Candidate]:
        """Incident ID to unit. Cases that cannot get one are left out."""
        chosen: dict[int, Candidate] = {}
        used: set[int] = set()
        for _, level in groupby(queue_order(incidents), key=urgency):
            group = list(level)
            options = [
                {c.ambulance_id: c for c in candidates[i.id] if c.ambulance_id not in used}
                for i in group
            ]
            units = sorted(set().union(*options))
            if not units:
                continue
            costs = np.full((len(group), len(units)), IMPOSSIBLE)
            for row, (incident, suitable) in enumerate(zip(group, options, strict=True)):
                for column, unit in enumerate(units):
                    if candidate := suitable.get(unit):
                        costs[row, column] = self.cost(incident, candidate)
            rows, columns = linear_sum_assignment(costs)
            for row, column in zip(rows.tolist(), columns.tolist(), strict=True):
                if costs[row, column] < IMPOSSIBLE:
                    chosen[group[row].id] = options[row][units[column]]
                    used.add(units[column])
        return chosen

    @staticmethod
    def cost(incident: WaitingIncident, candidate: Candidate) -> float:
        if incident.severity == Severity.P1:
            penalty = 0.0 if suits_p1(candidate) else NOT_SUITED
            return candidate.travel_seconds + penalty - incident.waited_seconds
        return cost(incident, candidate) - incident.waited_seconds
