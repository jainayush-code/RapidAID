"""What a driver does with an offer and a trip, and what happens when they stay silent."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.telemetry import offers
from app.dispatch.alerts import report_breakdown
from app.dispatch.models import ACTIVE, Assignment, AssignmentStatus, HoldStatus
from app.dispatch.release import held_bed, lock_incident, release_unit
from app.events.outbox import emit
from app.events.schema import EventType
from app.fleet.domain import UnitStatus
from app.fleet.models import Ambulance
from app.incidents.domain import TripEvent, TripStatus, next_status
from app.incidents.models import Incident


class OfferClosed(Exception):
    """The offer expired, was cancelled or is already finished."""


async def lock_trip(
    session: AsyncSession, assignment_id: int, driver_id: int
) -> tuple[Incident, Assignment] | None:
    """The driver's own active trip, with its incident locked. None if it is not theirs."""
    incident_id = await session.scalar(
        select(Assignment.incident_id)
        .join(Ambulance, Ambulance.id == Assignment.ambulance_id)
        .where(Assignment.id == assignment_id, Ambulance.driver_id == driver_id)
    )
    if incident_id is None:
        return None
    incident = await lock_incident(session, incident_id)
    # Read again: it may have expired while we waited for the lock.
    assignment = await session.get(Assignment, assignment_id, populate_existing=True)
    if incident is None or assignment is None or assignment.status not in ACTIVE:
        raise OfferClosed
    return incident, assignment


def move(incident: Incident, event: TripEvent) -> None:
    incident.status = next_status(TripStatus(incident.status), event)


async def accept(session: AsyncSession, incident: Incident, assignment: Assignment) -> None:
    if assignment.status == AssignmentStatus.ACCEPTED:
        return  # a second tap, or a retry after a lost reply
    if assignment.offer_expires_at <= datetime.now(UTC):
        raise OfferClosed
    move(incident, TripEvent.ACCEPT)
    assignment.status = AssignmentStatus.ACCEPTED
    unit = await session.get_one(Ambulance, assignment.ambulance_id)
    emit(session, incident, EventType.ASSIGNMENT_ACCEPTED, unit=unit.registration)
    offers.add(1, {"outcome": "accepted"})


async def replace_unit(
    session: AsyncSession, incident: Incident, event: TripEvent, unit_becomes: UnitStatus
) -> Ambulance | None:
    """Take the unit off this trip and put the patient back in the queue.

    The held bed stays: the patient is still going there. The unit is marked as failed for
    this incident, so the search will not send it straight back.
    """
    was_aboard = incident.status == TripStatus.TO_HOSPITAL or incident.patient_aboard
    left_pickup = incident.status == TripStatus.TO_HOSPITAL
    move(incident, event)
    unit = await release_unit(session, incident.id, AssignmentStatus.FAILED, unit_becomes)
    incident.waiting_since = datetime.now(UTC)
    if left_pickup and unit and unit.latitude is not None and unit.longitude is not None:
        # The patient is inside the stopped ambulance, so help must go there instead.
        incident.latitude, incident.longitude = unit.latitude, unit.longitude
    incident.patient_aboard = was_aboard
    return unit


async def break_down(
    session: AsyncSession, incident: Incident, assignment: Assignment, place: tuple[float, float]
) -> None:
    unit = await session.get_one(Ambulance, assignment.ambulance_id, with_for_update=True)
    unit.latitude, unit.longitude = place
    await session.flush()
    # Offline until its driver goes online again, once it is repaired.
    await replace_unit(session, incident, TripEvent.BREAK_DOWN, UnitStatus.OFFLINE)
    emit(
        session,
        incident,
        EventType.TRIP_REASSIGNED,
        unit=unit.registration,
        reason="breakdown",
    )
    await report_breakdown(session, incident)


async def reject(session: AsyncSession, incident: Incident) -> None:
    move(incident, TripEvent.REJECT)
    # The bed stays held: the next unit will take the same patient to the same place.
    unit = await release_unit(session, incident.id, AssignmentStatus.REJECTED, UnitStatus.AVAILABLE)
    emit(session, incident, EventType.OFFER_REJECTED, unit=unit.registration if unit else None)
    offers.add(1, {"outcome": "rejected"})


async def advance(session: AsyncSession, incident: Incident, event: TripEvent) -> None:
    move(incident, event)
    hold = await held_bed(session, incident.id)
    if event == TripEvent.COMPLETE:
        await release_unit(session, incident.id, AssignmentStatus.COMPLETED, UnitStatus.AVAILABLE)
        if hold:
            hold.status = HoldStatus.USED
    emit(
        session,
        incident,
        EventType.INCIDENT_COMPLETED if event == TripEvent.COMPLETE else EventType.TRIP_ADVANCED,
        hospital_id=hold.hospital_id if hold else None,
        trip_status=TripStatus(incident.status),
    )


async def expire(session: AsyncSession, assignment_id: int) -> Ambulance | None:
    """Returns the unit that lost the offer, or None if it was answered just in time."""
    incident_id = await session.scalar(
        select(Assignment.incident_id).where(Assignment.id == assignment_id)
    )
    incident = await lock_incident(session, incident_id) if incident_id else None
    assignment = await session.get(Assignment, assignment_id, populate_existing=True)
    if incident is None or assignment is None or assignment.status != AssignmentStatus.OFFERED:
        return None
    move(incident, TripEvent.EXPIRE)
    # Offline, so a driver who has walked away does not hold up the next patient.
    unit = await release_unit(session, incident.id, AssignmentStatus.EXPIRED, UnitStatus.OFFLINE)
    emit(session, incident, EventType.OFFER_EXPIRED, unit=unit.registration if unit else None)
    offers.add(1, {"outcome": "expired"})
    return unit
