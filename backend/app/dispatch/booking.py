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

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.live import Live
from app.core.telemetry import booking_seconds, continue_trace, first_offer_seconds, tracer
from app.dispatch import repository
from app.dispatch.matching import (
    BatchOptimal,
    Candidate,
    Strategy,
    WaitingIncident,
    explain,
    one_by_one,
    queue_order,
    why_not,
)
from app.dispatch.models import Assignment, BedHold, DispatchDecision
from app.dispatch.release import held_bed, lock_incident
from app.dispatch.travel import TravelTimes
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
class Search:
    incident: Incident
    candidates: list[Candidate]
    hospitals: list[repository.NearbyHospital]  # best first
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

    async def search(
        self, incident_id: int, at_least: int = 0
    ) -> tuple[Incident, list[repository.NearbyUnit]] | None:
        async with self.sessions() as session:
            incident = await session.get(Incident, incident_id)
            if incident is None or incident.status != TripStatus.REQUESTED:
                return None
            waited = (datetime.now(UTC) - incident.waiting_since).total_seconds()
            # After a long wait, ask again the drivers who said no earlier.
            ask_again = waited > self.settings.alert_no_unit_seconds
            return incident, await repository.nearby_units(
                session, incident, self.seen_since(), ask_again, at_least
            )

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
            found = await self.search(incident_id, at_least=len(incident_ids))
            if found is None:
                return Outcome.NOT_WAITING
            incident, units = found
            if not units:
                return Outcome.NO_UNIT
            # Traced only now: a case that waits an hour must not leave thousands of traces.
            with tracer.start_as_current_span(
                "ask for road times", continue_trace(incident.traceparent)
            ):
                candidates = await self.measure(incident, units)
            hospitals = await self.rank_hospitals(incident)
            return Search(incident, candidates, hospitals, time.perf_counter() - started)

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

        in_order = [one.id for one in queue_order(queue) if one.id in matched]
        beds = share_beds([searches[one] for one in in_order])
        booked = await asyncio.gather(
            *(in_turn(self.book(searches[one], choice(one), beds[one])) for one in matched)
        )
        return results | dict(zip(matched, booked, strict=True))

    async def book(self, search: Search, choice: Choice, hospitals: Sequence[int]) -> Outcome:
        incident = search.incident
        with tracer.start_as_current_span(
            "book a unit", continue_trace(incident.traceparent)
        ) as span:
            span.set_attribute("incident.id", incident.id)
            started = time.perf_counter()
            outcome = await self._book_choice(incident, choice, hospitals)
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

    async def _book_choice(
        self, incident: Incident, choice: Choice, hospitals: Sequence[int]
    ) -> Outcome:
        with tracer.start_as_current_span("booking transaction"):
            async with self.sessions() as session:
                outcome, driver_id = await self._book(session, incident.id, choice, hospitals)
                first = outcome == Outcome.OFFERED and await is_first_offer(session, incident.id)
                await session.commit()
        if first:
            delay = (datetime.now(UTC) - incident.created_at).total_seconds()
            first_offer_seconds.record(delay, {"severity": str(incident.severity)})
        await self.live.trip_changed(driver_id)
        return outcome

    async def rank_hospitals(self, incident: Incident) -> list[repository.NearbyHospital]:
        """Hospitals with a free bed: right specialty first, then shortest road time.
        None if the patient already has a bed, from an earlier unit."""
        place = (incident.latitude, incident.longitude)
        specialty = specialty_needed(Kind(incident.kind))
        async with self.sessions() as session:
            if await held_bed(session, incident.id):
                return []
            found = await repository.nearby_hospitals(session, incident.bed_type, specialty, place)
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
        await session.flush()
        await hold_bed(session, incident, hospitals)  # with no free bed the unit still goes
        return Outcome.OFFERED, unit.driver_id

    async def find_bed(self, incident_id: int) -> bool:
        """For a trip that started while every suitable bed was taken."""
        async with self.sessions() as session:
            incident = await session.get(Incident, incident_id)
            if incident is None:
                return False
        hospitals = await self.rank_hospitals(incident)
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


async def is_first_offer(session: AsyncSession, incident_id: int) -> bool:
    made = await session.scalar(
        select(func.count()).select_from(Assignment).where(Assignment.incident_id == incident_id)
    )
    return made == 1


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
