"""What a driver does with an offer and a trip, and what happens when they stay silent."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dispatch.models import ACTIVE, Assignment, AssignmentStatus, HoldStatus
from app.dispatch.release import held_bed, lock_incident, release_unit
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


async def accept(incident: Incident, assignment: Assignment) -> None:
    if assignment.status == AssignmentStatus.ACCEPTED:
        return  # a second tap, or a retry after a lost reply
    if assignment.offer_expires_at <= datetime.now(UTC):
        raise OfferClosed
    move(incident, TripEvent.ACCEPT)
    assignment.status = AssignmentStatus.ACCEPTED


async def reject(session: AsyncSession, incident: Incident) -> None:
    move(incident, TripEvent.REJECT)
    # The bed stays held: the next unit will take the same patient to the same place.
    await release_unit(session, incident.id, AssignmentStatus.REJECTED, UnitStatus.AVAILABLE)


async def advance(session: AsyncSession, incident: Incident, event: TripEvent) -> None:
    move(incident, event)
    if event == TripEvent.COMPLETE:
        await release_unit(session, incident.id, AssignmentStatus.COMPLETED, UnitStatus.AVAILABLE)
        hold = await held_bed(session, incident.id)
        if hold:
            hold.status = HoldStatus.USED


async def expire(session: AsyncSession, assignment_id: int) -> bool:
    incident_id = await session.scalar(
        select(Assignment.incident_id).where(Assignment.id == assignment_id)
    )
    incident = await lock_incident(session, incident_id) if incident_id else None
    assignment = await session.get(Assignment, assignment_id, populate_existing=True)
    if incident is None or assignment is None or assignment.status != AssignmentStatus.OFFERED:
        return False  # answered just in time
    move(incident, TripEvent.EXPIRE)
    # Offline, so a driver who has walked away does not hold up the next patient.
    await release_unit(session, incident.id, AssignmentStatus.EXPIRED, UnitStatus.OFFLINE)
    return True
