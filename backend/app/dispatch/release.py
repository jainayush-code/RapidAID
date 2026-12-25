"""Ends a booking and gives back what it held.

Lock order everywhere: incident, then ambulance, then bed. If two transactions always
lock in the same order, neither can hold what the other needs, so they cannot deadlock.
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.dispatch.models import ACTIVE, Assignment, AssignmentStatus, BedHold, HoldStatus
from app.events.outbox import emit
from app.events.schema import EventType
from app.fleet.domain import UnitStatus
from app.fleet.models import Ambulance
from app.hospitals.models import BedInventory
from app.incidents.models import Incident


async def lock_incident(session: AsyncSession, incident_id: int) -> Incident | None:
    """Every change to a trip starts here, so two changes to one trip take turns."""
    return await session.scalar(
        select(Incident)
        .where(Incident.id == incident_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def release_unit(
    session: AsyncSession, incident_id: int, outcome: AssignmentStatus, unit_becomes: UnitStatus
) -> Ambulance | None:
    """The caller must already hold the incident lock. Returns the unit, if there was one."""
    assignment = await session.scalar(
        select(Assignment)
        .where(Assignment.incident_id == incident_id, Assignment.status.in_(ACTIVE))
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        return None
    unit = await session.get_one(
        Ambulance, assignment.ambulance_id, with_for_update=True, populate_existing=True
    )
    assignment.status = outcome
    unit.status = unit_becomes
    return unit


async def held_bed(session: AsyncSession, incident_id: int) -> BedHold | None:
    return await session.scalar(
        select(BedHold)
        .where(BedHold.incident_id == incident_id, BedHold.status == HoldStatus.HELD)
        .execution_options(populate_existing=True)
    )


async def release_bed(session: AsyncSession, incident: Incident) -> None:
    """The caller must already hold the incident lock."""
    hold = await held_bed(session, incident.id)
    if hold is None:
        return
    hold.status = HoldStatus.RELEASED
    emit(session, incident, EventType.BED_RELEASED, hospital_id=hold.hospital_id)
    # Added in the database, not in Python, so a change made meanwhile is not lost.
    await session.execute(
        update(BedInventory)
        .where(BedInventory.hospital_id == hold.hospital_id, BedInventory.bed_type == hold.bed_type)
        .values(available=BedInventory.available + 1)
    )
