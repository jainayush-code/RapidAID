from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, exists, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.dispatch.models import ACTIVE, Assignment, AssignmentStatus, BedHold, HoldStatus
from app.fleet.models import Ambulance
from app.hospitals.models import Hospital
from app.identity.domain import Role
from app.identity.models import User
from app.incidents.models import Incident


@dataclass(frozen=True)
class TripView:
    incident: Incident
    unit: str | None
    hospital: str | None
    replacing: bool  # an earlier unit dropped out


async def trips(session: AsyncSession, *where: ColumnElement[bool], limit: int) -> list[TripView]:
    """One query for the whole list, however many incidents it has."""
    failed = aliased(Assignment)
    rows = await session.execute(
        select(
            Incident,
            Ambulance.registration,
            Hospital.name,
            exists().where(
                failed.incident_id == Incident.id, failed.status == AssignmentStatus.FAILED
            ),
        )
        .outerjoin(
            Assignment,
            and_(
                Assignment.incident_id == Incident.id,
                Assignment.status.in_((*ACTIVE, AssignmentStatus.COMPLETED)),
            ),
        )
        .outerjoin(Ambulance, Ambulance.id == Assignment.ambulance_id)
        .outerjoin(
            BedHold,
            and_(BedHold.incident_id == Incident.id, BedHold.status != HoldStatus.RELEASED),
        )
        .outerjoin(Hospital, Hospital.id == BedHold.hospital_id)
        .where(*where)
        .order_by(Incident.id.desc())
        .limit(limit)
    )
    return [TripView(*row) for row in rows]


async def by_key(session: AsyncSession, caller_id: int, key: str) -> Incident | None:
    return await session.scalar(
        select(Incident).where(Incident.caller_id == caller_id, Incident.idempotency_key == key)
    )


async def may_read_note(session: AsyncSession, user: User, incident: Incident) -> bool:
    """Only the caller and people treating this patient."""
    if user.role == Role.DISPATCHER:
        return True
    if user.role == Role.CALLER:
        return incident.caller_id == user.id
    treating: Sequence[ColumnElement[bool]]
    if user.role == Role.DRIVER:
        treating = [Ambulance.driver_id == user.id, Assignment.status.in_(ACTIVE)]
    elif user.role == Role.HOSPITAL:
        treating = [BedHold.hospital_id == user.hospital_id, BedHold.status == HoldStatus.HELD]
    else:
        return False
    found = await session.scalar(
        select(Incident.id)
        .outerjoin(Assignment, Assignment.incident_id == Incident.id)
        .outerjoin(Ambulance, Ambulance.id == Assignment.ambulance_id)
        .outerjoin(BedHold, BedHold.incident_id == Incident.id)
        .where(Incident.id == incident.id, *treating)
        .limit(1)
    )
    return found is not None


def visible_to(user: User) -> ColumnElement[bool]:
    return true() if user.role == Role.DISPATCHER else Incident.caller_id == user.id
