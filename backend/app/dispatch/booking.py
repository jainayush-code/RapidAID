"""Finds a unit and a bed for one incident and books them together.

Slow work (searching, road times) happens first and holds no lock. The booking itself is
one short transaction that locks the incident, then the unit, then the bed, and checks
everything again, because the world may have changed while we were choosing.
"""

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, auto

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.live import Live
from app.core.telemetry import booking_seconds, continue_trace, first_offer_seconds, tracer
from app.dispatch import repository
from app.dispatch.matching import (
    BatchOptimal,
    Candidate,
    OnTheWay,
    Strategy,
    WaitingIncident,
    explain,
    one_by_one,
    queue_order,
    why_not,
    worth_diverting,
)
from app.dispatch.models import (
    Assignment,
    AssignmentStatus,
    BedHold,
    DispatchDecision,
    HoldStatus,
)
from app.dispatch.release import held_bed, lock_incident
from app.dispatch.travel import TravelTimes, estimate
from app.events.outbox import emit
from app.events.schema import EventType
from app.fleet.domain import Equipment, UnitStatus
from app.fleet.models import Ambulance
from app.hospitals.models import BedInventory
from app.incidents.domain import (
    Kind,
    Severity,
    TripEvent,
    TripStatus,
    next_status,
    specialty_needed,
)
from app.incidents.models import Incident

BED_HOLD = timedelta(minutes=15)
ROUND = 25  # cases served together
AT_ONCE = 10  # searches or bookings side by side, the size of the connection pool
NEEDS_BED = (
    TripStatus.OFFERED,
    TripStatus.ACCEPTED,
    TripStatus.AT_PICKUP,
    TripStatus.TO_HOSPITAL,
)


class Outcome(Enum):
    OFFERED = auto()
    NO_UNIT = auto()
    UNITS_TAKEN = auto()  # there were some, but others booked them first
    NOT_WAITING = auto()


@dataclass(frozen=True)
class Found:
    incident: Incident
    units: list[repository.NearbyUnit]
    on_the_way: list[repository.DivertibleUnit]
    hospitals: list[repository.NearbyHospital]
    first: bool


@dataclass(frozen=True)
class Search:
    incident: Incident
    candidates: list[Candidate]
    on_the_way: list[tuple[OnTheWay, int]]  # with the case each one is driving to
    hospitals: list[repository.NearbyHospital]  # best first
    first: bool  # no unit has been asked for this case before
    seconds: float


@dataclass(frozen=True)
class Choice:
    """Units to try, best first, and what to write down about them."""

    strategy: str
    ranked: Sequence[Candidate]
    considered: Sequence[Candidate]
    extra_reasons: Sequence[str] = ()
    notes: Mapping[int, str] = field(default_factory=dict)  # by unit, instead of the usual


class Booker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        travel: TravelTimes,
        strategy: Strategy,
        settings: Settings,
        live: Live,
    ) -> None:
        self.sessions = sessions
        self.travel = travel
        self.strategy = strategy
        self.settings = settings
        self.live = live

    def seen_since(self) -> datetime:
        return datetime.now(UTC) - timedelta(seconds=self.settings.position_max_age_seconds)

    async def search(self, incident_id: int, at_least: int = 0) -> Found | None:
        """Everything the choice needs, read in one short transaction."""
        async with self.sessions() as session:
            row = (
                await session.execute(
                    select(
                        Incident,
                        exists().where(Assignment.incident_id == Incident.id),
                        exists().where(
                            BedHold.incident_id == Incident.id, BedHold.status == HoldStatus.HELD
                        ),
                    ).where(Incident.id == incident_id, Incident.status == TripStatus.REQUESTED)
                )
            ).one_or_none()
            if row is None:
                return None
            incident, asked_before, has_bed = row
            waited = (datetime.now(UTC) - incident.waiting_since).total_seconds()
            # After a long wait, ask again the drivers who said no earlier.
            ask_again = waited > self.settings.alert_no_unit_seconds
            units = await repository.nearby_units(
                session, incident, self.seen_since(), ask_again, at_least
            )
            on_the_way = (
                await repository.divertible_units(session, incident, self.seen_since())
                if self.settings.diversion and incident.severity == Severity.P1
                else []
            )
            # A bed kept from an earlier unit is still theirs: the patient has not moved.
            hospitals = (
                []
                if has_bed or not (units or on_the_way)
                else await self.free_beds(session, incident)
            )
        return Found(incident, units, on_the_way, hospitals, first=not asked_before)

    async def find_unit(self, incident_id: int) -> Outcome:
        result = (await self.serve([incident_id]))[incident_id]
        if isinstance(result, Exception):
            raise result
        return result

    async def serve(
        self, incident_ids: Sequence[int], surge: bool = False
    ) -> dict[int, Outcome | Exception]:
        """One round for up to ROUND cases: look for units side by side, choose in memory, then
        book side by side.

        Choosing is the only step where cases compete, and it handles them in strict order. So
        a P1 still comes before every P3, although the slow steps no longer wait in line.
        """
        turns = asyncio.Semaphore(AT_ONCE)

        async def in_turn[T](work: Awaitable[T]) -> T | Exception:
            async with turns:
                try:
                    return await work
                except Exception as error:  # one broken case must not stop the rest
                    return error

        async def look(incident_id: int) -> Search | Outcome:
            started = time.perf_counter()
            found = await self.search(incident_id, len(incident_ids) if surge else 0)
            if found is None:
                return Outcome.NOT_WAITING
            incident = found.incident
            if not (found.units or found.on_the_way):
                return Outcome.NO_UNIT
            # Traced only now: a case that waits an hour must not leave thousands of traces.
            with tracer.start_as_current_span(
                "ask for road times", continue_trace(incident.traceparent)
            ):
                candidates = await self.measure(incident, found.units)
                on_the_way = await self.measure_on_the_way(incident, found.on_the_way)
                hospitals = await self.rank_hospitals(incident, found.hospitals)
            seconds = time.perf_counter() - started
            return Search(incident, candidates, on_the_way, hospitals, found.first, seconds)

        looked = await asyncio.gather(*(in_turn(look(one)) for one in incident_ids))
        results: dict[int, Outcome | Exception] = {}
        searches: dict[int, Search] = {}
        for incident_id, found in zip(incident_ids, looked, strict=True):
            if isinstance(found, Search):
                searches[incident_id] = found
                results[incident_id] = Outcome.UNITS_TAKEN  # unless it gets one below
            else:
                results[incident_id] = found

        queue = [waiting_now(search.incident) for search in searches.values()]
        options = {incident_id: search.candidates for incident_id, search in searches.items()}
        if surge:
            matched = BatchOptimal().match(queue, options)
        else:
            matched = one_by_one(self.strategy, queue, options)
        given = {unit.ambulance_id for unit in matched.values()}

        def choice(incident_id: int) -> Choice:
            candidates, chosen = options[incident_id], matched[incident_id]
            taken = given - {chosen.ambulance_id}
            notes = dict.fromkeys(taken, "Sent to another case")
            if surge:
                together = f"Surge mode: chosen together with {len(matched) - 1} other case(s)"
                return Choice(BatchOptimal.name, [chosen], candidates, [together], notes)
            waiting = waiting_now(searches[incident_id].incident)
            ranked = self.strategy.rank(
                waiting, [c for c in candidates if c.ambulance_id not in taken]
            )
            return Choice(self.strategy.name, ranked, candidates, notes=notes)

        called_back = self.call_back(queue, searches, matched)
        for incident_id in called_back:
            matched.pop(incident_id, None)
        in_order = [one.id for one in queue_order(queue) if one.id in {*matched, *called_back}]
        beds = share_beds([searches[one] for one in in_order])
        booked = await asyncio.gather(
            *(in_turn(self.book(searches[one], choice(one), beds[one])) for one in matched)
        )
        results |= dict(zip(matched, booked, strict=True))
        # After the ordinary bookings, one by one: each of these changes two cases.
        for incident_id, (unit, other_id) in called_back.items():
            results[incident_id] = await in_turn(
                self.divert(searches[incident_id], unit, other_id, beds[incident_id])
            )
        return results

    def call_back(
        self,
        queue: Sequence[WaitingIncident],
        searches: Mapping[int, Search],
        matched: Mapping[int, Candidate],
    ) -> dict[int, tuple[Candidate, int]]:
        """P1 cases that are better served by a unit on its way to a minor case."""
        chosen: dict[int, tuple[Candidate, int]] = {}
        used: set[int] = set()
        for waiting in queue_order(queue):
            left = {
                unit.candidate.ambulance_id: (unit, other_id)
                for unit, other_id in searches[waiting.id].on_the_way
                if unit.candidate.ambulance_id not in used
            }
            best = worth_diverting(waiting, matched.get(waiting.id), [u for u, _ in left.values()])
            if best:
                used.add(best.candidate.ambulance_id)
                chosen[waiting.id] = (
                    left[best.candidate.ambulance_id][0].candidate,
                    left[best.candidate.ambulance_id][1],
                )
        return chosen

    async def divert(
        self, search: Search, unit: Candidate, other_id: int, hospitals: Sequence[int]
    ) -> Outcome:
        """Take a unit off a minor case and offer it this one, in one transaction. The minor
        case goes back to the queue with its bed and its place."""
        with tracer.start_as_current_span(
            "call back a unit", continue_trace(search.incident.traceparent)
        ) as span:
            span.set_attribute("incident.id", search.incident.id)
            async with self.sessions() as session:
                outcome, driver_id = await self._divert(
                    session, search.incident.id, unit, other_id, search, hospitals
                )
                await session.commit()
        await self.live.trip_changed(driver_id)
        return outcome

    async def _divert(
        self,
        session: AsyncSession,
        incident_id: int,
        chosen: Candidate,
        other_id: int,
        search: Search,
        hospitals: Sequence[int],
    ) -> tuple[Outcome, int | None]:
        # In the same order as everywhere else: incidents by ID, then the unit.
        locked = {one: await lock_incident(session, one) for one in sorted((incident_id, other_id))}
        incident, other = locked[incident_id], locked[other_id]
        if incident is None or incident.status != TripStatus.REQUESTED:
            return Outcome.NOT_WAITING, None
        assignment = await session.scalar(
            select(Assignment).where(
                Assignment.incident_id == other_id,
                Assignment.ambulance_id == chosen.ambulance_id,
                Assignment.status == AssignmentStatus.ACCEPTED,
            )
        )
        if (
            other is None
            or assignment is None
            or other.status != TripStatus.ACCEPTED  # it has just arrived
            or other.severity < Severity.P3
            or other.diverted
        ):
            return Outcome.UNITS_TAKEN, None
        unit = await session.get_one(Ambulance, chosen.ambulance_id, with_for_update=True)
        other.status = next_status(TripStatus.ACCEPTED, TripEvent.DIVERT)
        other.diverted = True
        other.waiting_since = datetime.now(UTC)
        assignment.status = AssignmentStatus.DIVERTED
        emit(
            session,
            other,
            EventType.TRIP_REASSIGNED,
            unit=unit.registration,
            reason=AssignmentStatus.DIVERTED,
        )
        await session.flush()  # the unit must be free of its old trip before it gets a new one
        others = [c for c in search.candidates if c.ambulance_id != chosen.ambulance_id]
        choice = Choice(
            "diversion",
            [chosen],
            [chosen, *others],
            [f"Called back from #{other_id}, a P{other.severity}, because this is a P1"],
        )
        await self._offer(session, incident, unit, chosen, choice, set(), hospitals)
        return Outcome.OFFERED, unit.driver_id

    async def book(self, search: Search, choice: Choice, hospitals: Sequence[int]) -> Outcome:
        incident = search.incident
        with tracer.start_as_current_span(
            "book a unit", continue_trace(incident.traceparent)
        ) as span:
            span.set_attribute("incident.id", incident.id)
            started = time.perf_counter()
            outcome = await self._book_choice(search, choice, hospitals)
            span.set_attribute("outcome", outcome.name.lower())
            seconds = search.seconds + time.perf_counter() - started
            booking_seconds.record(seconds, {"outcome": outcome.name.lower()})
        return outcome

    async def measure(
        self, incident: Incident, units: list[repository.NearbyUnit]
    ) -> list[Candidate]:
        place = (incident.latitude, incident.longitude)
        times = await self.travel.to_one([(u.latitude, u.longitude) for u in units], place)
        return [
            Candidate(unit.id, Equipment(unit.equipment), seconds, unit.leaves_area_empty)
            for unit, seconds in zip(units, times, strict=True)
        ]

    async def measure_on_the_way(
        self, incident: Incident, units: Sequence[repository.DivertibleUnit]
    ) -> list[tuple[OnTheWay, int]]:
        if not units:
            return []
        places = [(unit.latitude, unit.longitude) for unit in units]
        times = await self.travel.to_one(places, (incident.latitude, incident.longitude))
        return [
            (
                OnTheWay(
                    Candidate(unit.id, Equipment(unit.equipment), seconds),
                    Severity(unit.severity),
                    # An estimate is enough here. It only decides whether they are almost there.
                    estimate(place, (unit.patient_latitude, unit.patient_longitude)),
                    unit.diverted,
                ),
                unit.incident_id,
            )
            for unit, place, seconds in zip(units, places, times, strict=True)
        ]

    async def _book_choice(
        self, search: Search, choice: Choice, hospitals: Sequence[int]
    ) -> Outcome:
        incident = search.incident
        with tracer.start_as_current_span("booking transaction"):
            async with self.sessions() as session:
                outcome, driver_id = await self._book(session, incident.id, choice, hospitals)
                await session.commit()
        if outcome == Outcome.OFFERED and search.first:
            delay = (datetime.now(UTC) - incident.created_at).total_seconds()
            first_offer_seconds.record(delay, {"severity": str(incident.severity)})
        await self.live.trip_changed(driver_id)
        return outcome

    async def free_beds(
        self, session: AsyncSession, incident: Incident
    ) -> list[repository.NearbyHospital]:
        place = (incident.latitude, incident.longitude)
        specialty = specialty_needed(Kind(incident.kind))
        return await repository.nearby_hospitals(session, incident.bed_type, specialty, place)

    async def rank_hospitals(
        self, incident: Incident, found: Sequence[repository.NearbyHospital]
    ) -> list[repository.NearbyHospital]:
        """Right specialty first, then shortest road time."""
        place = (incident.latitude, incident.longitude)
        times = await self.travel.from_one(place, [(h.latitude, h.longitude) for h in found])
        ranked = sorted(
            zip(found, times, strict=True), key=lambda pair: (not pair[0].has_specialty, pair[1])
        )
        return [hospital for hospital, _ in ranked]

    async def _book(
        self,
        session: AsyncSession,
        incident_id: int,
        choice: Choice,
        hospitals: Sequence[int],
    ) -> tuple[Outcome, int | None]:
        incident = await lock_incident(session, incident_id)
        if incident is None or incident.status != TripStatus.REQUESTED:
            return Outcome.NOT_WAITING, None  # cancelled or booked while we were choosing
        taken: set[int] = set()
        for candidate in choice.ranked:
            unit = await session.scalar(
                select(Ambulance)
                .where(
                    Ambulance.id == candidate.ambulance_id,
                    Ambulance.status == UnitStatus.AVAILABLE,
                    Ambulance.last_seen_at >= self.seen_since(),
                )
                # Never wait for a unit: whoever holds it is probably booking it.
                .with_for_update(skip_locked=True)
            )
            if unit is not None:
                break
            taken.add(candidate.ambulance_id)
        else:
            return Outcome.UNITS_TAKEN, None

        await self._offer(session, incident, unit, candidate, choice, taken, hospitals)
        return Outcome.OFFERED, unit.driver_id

    async def _offer(
        self,
        session: AsyncSession,
        incident: Incident,
        unit: Ambulance,
        candidate: Candidate,
        choice: Choice,
        taken: set[int],
        hospitals: Sequence[int],
    ) -> None:
        """Both rows are locked. Write the offer, the reasons and the bed."""
        unit.status = UnitStatus.BUSY
        incident.status = next_status(TripStatus.REQUESTED, TripEvent.OFFER)
        assignment = Assignment(
            incident_id=incident.id,
            ambulance_id=unit.id,
            offer_expires_at=datetime.now(UTC) + timedelta(seconds=self.settings.offer_seconds),
        )
        session.add(assignment)
        await session.flush()

        waiting = waiting_now(incident)

        def note(other: Candidate) -> str:
            if other.ambulance_id == candidate.ambulance_id:
                return "Chosen"
            if other.ambulance_id in taken:
                return "Taken by another case a moment earlier"
            return choice.notes.get(other.ambulance_id) or why_not(waiting, candidate, other)

        session.add(
            DispatchDecision(
                incident_id=incident.id,
                ambulance_id=unit.id,
                assignment_id=assignment.id,
                strategy=choice.strategy,
                reasons=[*explain(waiting, candidate, choice.considered), *choice.extra_reasons],
                candidates=[asdict(c) | {"note": note(c)} for c in choice.considered],
            )
        )
        emit(session, incident, EventType.OFFER_CREATED, unit=unit.registration)
        with session.no_autoflush:  # everything above is saved together with the bed
            await hold_bed(session, incident, hospitals)  # with no free bed the unit still goes

    async def find_bed(self, incident_id: int) -> bool:
        """For a trip that started while every suitable bed was taken."""
        async with self.sessions() as session:
            incident = await session.get(Incident, incident_id)
            if incident is None:
                return False
            found = await self.free_beds(session, incident)
        hospitals = await self.rank_hospitals(incident, found)
        if not hospitals:
            return False
        async with self.sessions() as session:
            locked = await lock_incident(session, incident_id)
            if locked is None or locked.status not in NEEDS_BED:
                return False
            held = await hold_bed(session, locked, [hospital.id for hospital in hospitals])
            await session.commit()
            return held


def share_beds(searches: Sequence[Search]) -> dict[int, list[int]]:
    """Hospitals each case may try, best first. The cases must be in the order they are served.

    Bookings of one round run side by side, so without this the last bed would go to whichever
    booking happened to be quickest, and that could be a P3 ahead of a P1.
    """
    promised: Counter[tuple[int, str]] = Counter()
    result = {}
    for search in searches:
        bed = search.incident.bed_type
        left = [h.id for h in search.hospitals if promised[h.id, bed] < h.free_beds]
        promised.update((hospital, bed) for hospital in left[:1])
        result[search.incident.id] = left
    return result


def waiting_now(incident: Incident) -> WaitingIncident:
    waited = (datetime.now(UTC) - incident.created_at).total_seconds()
    return WaitingIncident(incident.id, Severity(incident.severity), waited)


async def hold_bed(session: AsyncSession, incident: Incident, hospitals: Sequence[int]) -> bool:
    """The caller must already hold the incident lock."""
    if await held_bed(session, incident.id):
        return True  # kept from an earlier offer: the patient has not moved
    for hospital_id in hospitals:
        # One statement checks and subtracts, so two patients cannot get the last bed.
        taken = await session.scalar(
            update(BedInventory)
            .where(
                BedInventory.hospital_id == hospital_id,
                BedInventory.bed_type == incident.bed_type,
                BedInventory.available > 0,
            )
            .values(available=BedInventory.available - 1)
            .returning(BedInventory.hospital_id)
            .execution_options(synchronize_session=False)
        )
        if taken is not None:
            session.add(
                BedHold(
                    incident_id=incident.id,
                    hospital_id=hospital_id,
                    bed_type=incident.bed_type,
                    expires_at=datetime.now(UTC) + BED_HOLD,
                )
            )
            emit(session, incident, EventType.BED_HELD, hospital_id=hospital_id)
            await session.flush()
            return True
    return False
