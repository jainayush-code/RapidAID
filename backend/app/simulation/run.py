"""Plays one day of an invented city with one strategy, jumping from event to event.

The dispatch rules are the real ones, imported from app.dispatch.matching. Only the people,
roads and clock are simulated.
"""

import heapq
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from app.dispatch.matching import (
    BatchOptimal,
    Candidate,
    NearestFirst,
    OnTheWay,
    PriorityAware,
    Strategy,
    WaitingIncident,
    queue_order,
    worth_diverting,
)
from app.dispatch.repository import AREA_METRES, NEAREST_ADVANCED, NEAREST_UNITS
from app.dispatch.travel import METRES_PER_SECOND, ROADS_ARE_LONGER, Point, estimate
from app.fleet.domain import Equipment
from app.incidents.domain import Severity
from app.simulation.city import SimCity, SimIncident, SimUnit, travel_seconds

OFFER_SECONDS = 30.0
SILENT_FOR = 20 * 60.0  # then the driver notices and goes online again
ASK_AGAIN_AFTER = 120.0
AREA_SECONDS = AREA_METRES * ROADS_ARE_LONGER / METRES_PER_SECOND


class StrategyName(StrEnum):
    NEAREST_FIRST = "nearest_first"
    PRIORITY_AWARE = "priority_aware"
    BATCH_OPTIMAL = "batch_optimal"
    WITH_DIVERSION = "with_diversion"  # priority aware, and may call a unit back


ONE_BY_ONE: dict[StrategyName, Strategy] = {
    StrategyName.NEAREST_FIRST: NearestFirst(),
    StrategyName.PRIORITY_AWARE: PriorityAware(),
    StrategyName.WITH_DIVERSION: PriorityAware(),
}


@dataclass(frozen=True)
class Served:
    incident: SimIncident
    unit: SimUnit
    response_seconds: float  # from the SOS until the unit reaches the patient


@dataclass
class UnitState:
    unit: SimUnit
    free: bool = True
    # Where it is: driving from start (since left) towards end.
    start: Point = (0.0, 0.0)
    end: Point = (0.0, 0.0)
    left: float = 0.0
    # The patient it is driving to, until it arrives.
    towards: SimIncident | None = None
    arrives: float = 0.0
    trip: int = 0  # changes with each trip, so that an old plan is not carried out

    def place(self, now: float) -> Point:
        total = travel_seconds(self.start, self.end, self.left)
        part = 1.0 if total == 0 else min(1.0, (now - self.left) / total)
        return (
            self.start[0] + part * (self.end[0] - self.start[0]),
            self.start[1] + part * (self.end[1] - self.start[1]),
        )

    def drive(self, start: Point, end: Point, now: float) -> float:
        """Returns the arrival time."""
        self.start, self.end, self.left = start, end, now
        return now + travel_seconds(start, end, now)


@dataclass
class Day:
    city: SimCity
    strategy: StrategyName
    now: float = 0.0
    waiting: dict[int, SimIncident] = field(default_factory=dict)
    refused: dict[int, set[int]] = field(default_factory=dict)
    diverted: set[int] = field(default_factory=set)  # patients who lost a unit this way
    served: list[Served] = field(default_factory=list)
    events: list[tuple[float, int, Callable[[], None]]] = field(default_factory=list)
    count: int = 0

    def __post_init__(self) -> None:
        self.units = {u.id: UnitState(u, start=u.base, end=u.base) for u in self.city.units}

    def at(self, when: float, action: Callable[[], None]) -> None:
        self.count += 1  # keeps events of the same moment in a fixed order
        heapq.heappush(self.events, (when, self.count, action))

    def play(self) -> list[Served]:
        for incident in self.city.incidents:
            self.at(incident.at, lambda i=incident: self.arrive(i))  # type: ignore[misc]
        while self.events:
            self.now, _, action = heapq.heappop(self.events)
            action()
            self.dispatch()
        return self.served

    def arrive(self, incident: SimIncident) -> None:
        self.waiting[incident.id] = incident

    def dispatch(self) -> None:
        free = [(state, state.place(self.now)) for state in self.units.values() if state.free]
        may_divert = self.strategy == StrategyName.WITH_DIVERSION
        if not self.waiting or not (free or may_divert):
            return
        queue = queue_order(
            [WaitingIncident(i.id, i.severity, self.now - i.at) for i in self.waiting.values()]
        )
        if self.strategy == StrategyName.BATCH_OPTIMAL:
            nearest = max(NEAREST_UNITS, len(queue))
            options = {w.id: self.candidates(w, free, nearest) for w in queue}
            for incident_id, chosen in BatchOptimal().match(queue, options).items():
                self.offer(self.waiting[incident_id], chosen)
            return
        rule = ONE_BY_ONE[self.strategy]
        for waiting in queue:
            free = [(state, place) for state, place in free if state.free]
            ranked = rule.rank(waiting, self.candidates(waiting, free, NEAREST_UNITS))
            best = ranked[0] if ranked else None
            if self.strategy == StrategyName.WITH_DIVERSION and (
                taken := worth_diverting(waiting, best, self.on_the_way(waiting))
            ):
                self.call_back(self.units[taken.candidate.ambulance_id])
                best = taken.candidate
            if best:
                self.offer(self.waiting[waiting.id], best)

    def candidates(
        self, waiting: WaitingIncident, free: Sequence[tuple[UnitState, Point]], how_many: int
    ) -> list[Candidate]:
        """The same choice of units as the real search in app.dispatch.repository."""
        incident = self.waiting[waiting.id]
        no = self.refused.get(incident.id, set())
        if waiting.waited_seconds > ASK_AGAIN_AFTER:
            no = set()
        near = sorted(
            (
                (travel_seconds(place, incident.place, self.now), state.unit, place)
                for state, place in free
                if state.unit.id not in no
            ),
            key=lambda row: (row[0], row[1].id),
        )
        chosen = near[:how_many]
        if incident.severity == Severity.P1:
            advanced = [row for row in near if row[1].equipment == Equipment.ADVANCED]
            chosen += [row for row in advanced[:NEAREST_ADVANCED] if row not in chosen]
        return [
            Candidate(
                unit.id,
                unit.equipment,
                seconds,
                leaves_area_empty=not any(
                    other.unit.id != unit.id and estimate(place, there) <= AREA_SECONDS
                    for other, there in free
                ),
            )
            for seconds, unit, place in chosen
        ]

    def on_the_way(self, waiting: WaitingIncident) -> list[OnTheWay]:
        incident = self.waiting[waiting.id]
        no = self.refused.get(incident.id, set())
        return [
            OnTheWay(
                Candidate(
                    state.unit.id,
                    state.unit.equipment,
                    travel_seconds(state.place(self.now), incident.place, self.now),
                ),
                state.towards.severity,
                state.arrives - self.now,
                state.towards.id in self.diverted,
            )
            for state in self.units.values()
            if state.towards is not None and state.unit.id not in no
        ]

    def call_back(self, state: UnitState) -> None:
        left = state.towards
        assert left is not None  # noqa: S101 - only units on the way are called back
        self.diverted.add(left.id)
        self.waiting[left.id] = left
        state.towards = None
        state.trip += 1

    def offer(self, incident: SimIncident, chosen: Candidate) -> None:
        state = self.units[chosen.ambulance_id]
        place = state.place(self.now)
        state.free = False
        state.start = state.end = place  # it stops to read the offer
        del self.waiting[incident.id]
        answer, seconds = self.city.answer(incident.id, state.unit.id)
        if incident.id in self.refused and state.unit.id in self.refused[incident.id]:
            answer = "accepts"  # asked a second time, because nobody else would go
        if answer == "accepts":
            self.at(self.now + seconds, lambda: self.go(incident, state))
        elif answer == "refuses":
            self.at(self.now + seconds, lambda: self.give_back(incident, state))
            self.at(self.now + seconds, lambda: self.release(state))
        else:
            self.at(self.now + OFFER_SECONDS, lambda: self.give_back(incident, state))
            self.at(self.now + OFFER_SECONDS + SILENT_FOR, lambda: self.release(state))

    def give_back(self, incident: SimIncident, state: UnitState) -> None:
        self.refused.setdefault(incident.id, set()).add(state.unit.id)
        self.waiting[incident.id] = incident

    def release(self, state: UnitState) -> None:
        """Free again, and driving back to its base."""
        state.free = True
        state.drive(state.end, state.unit.base, self.now)

    def go(self, incident: SimIncident, state: UnitState) -> None:
        state.trip += 1
        trip = state.trip
        state.towards = incident
        state.arrives = state.drive(state.end, incident.place, self.now)

        def reach() -> None:
            if state.trip != trip:
                return  # called back on the way
            state.towards = None
            self.served.append(Served(incident, state.unit, self.now - incident.at))
            self.at(self.now + incident.scene_seconds, to_hospital)

        def to_hospital() -> None:
            there = state.drive(incident.place, self.city.hospital_for(incident), self.now)
            self.at(there + incident.handover_seconds, lambda: self.release(state))

        self.at(state.arrives, reach)


def simulate(city: SimCity, strategy: StrategyName) -> list[Served]:
    return Day(city, strategy).play()
