"""Finds a unit and a bed for one incident and books them together.

Slow work (searching, road times) happens first and holds no lock. The booking itself is
one short transaction that locks the incident, then the unit, then the bed, and checks
everything again, because the world may have changed while we were choosing.
"""

from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from enum import Enum, auto

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.dispatch import repository
from app.dispatch.matching import Candidate, Strategy, WaitingIncident, explain
from app.dispatch.models import Assignment, BedHold, DispatchDecision
from app.dispatch.release import held_bed, lock_incident
from app.dispatch.travel import TravelTimes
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


class Booker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        travel: TravelTimes,
        strategy: Strategy,
        settings: Settings,
    ) -> None:
        self.sessions = sessions
        self.travel = travel
        self.strategy = strategy
        self.settings = settings

    def seen_since(self) -> datetime:
        return datetime.now(UTC) - timedelta(seconds=self.settings.position_max_age_seconds)

    async def find_unit(self, incident_id: int) -> Outcome:
        async with self.sessions() as session:
            incident = await session.get(Incident, incident_id)
            if incident is None or incident.status != TripStatus.REQUESTED:
                return Outcome.NOT_WAITING
            units = await repository.nearby_units(session, incident, self.seen_since())
        if not units:
            return Outcome.NO_UNIT

        place = (incident.latitude, incident.longitude)
        times = await self.travel.to_one([(u.latitude, u.longitude) for u in units], place)
        candidates = [
            Candidate(unit.id, Equipment(unit.equipment), seconds, unit.leaves_area_empty)
            for unit, seconds in zip(units, times, strict=True)
        ]
        waiting = WaitingIncident(
            incident.id,
            Severity(incident.severity),
            (datetime.now(UTC) - incident.created_at).total_seconds(),
        )
        hospitals = await self.rank_hospitals(incident)

        async with self.sessions() as session:
            outcome = await self._book(session, waiting, candidates, hospitals)
            await session.commit()
        return outcome

    async def rank_hospitals(self, incident: Incident) -> list[int]:
        """Hospitals with a free bed: right specialty first, then shortest road time."""
        place = (incident.latitude, incident.longitude)
        specialty = specialty_needed(Kind(incident.kind))
        async with self.sessions() as session:
            found = await repository.nearby_hospitals(session, incident.bed_type, specialty, place)
        times = await self.travel.from_one(place, [(h.latitude, h.longitude) for h in found])
        ranked = sorted(
            zip(found, times, strict=True), key=lambda pair: (not pair[0].has_specialty, pair[1])
        )
        return [hospital.id for hospital, _ in ranked]

    async def _book(
        self,
        session: AsyncSession,
        waiting: WaitingIncident,
        candidates: Sequence[Candidate],
        hospitals: Sequence[int],
    ) -> Outcome:
        incident = await lock_incident(session, waiting.id)
        if incident is None or incident.status != TripStatus.REQUESTED:
            return Outcome.NOT_WAITING  # cancelled or booked while we were choosing
        for candidate in self.strategy.rank(waiting, candidates):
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
        else:
            return Outcome.UNITS_TAKEN

        unit.status = UnitStatus.BUSY
        incident.status = next_status(TripStatus.REQUESTED, TripEvent.OFFER)
        session.add(
            Assignment(
                incident_id=incident.id,
                ambulance_id=unit.id,
                offer_expires_at=datetime.now(UTC) + timedelta(seconds=self.settings.offer_seconds),
            )
        )
        session.add(
            DispatchDecision(
                incident_id=incident.id,
                ambulance_id=unit.id,
                strategy=self.strategy.name,
                reasons=explain(waiting, candidate, candidates),
                candidates=[asdict(c) for c in candidates],
            )
        )
        await session.flush()
        await hold_bed(session, incident, hospitals)  # with no free bed the unit still goes
        return Outcome.OFFERED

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
            held = await hold_bed(session, locked, hospitals)
            await session.commit()
            return held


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
            await session.flush()
            return True
    return False
