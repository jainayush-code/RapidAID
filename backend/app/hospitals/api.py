from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.audit.models import record
from app.core.db import Db
from app.dispatch.models import BedHold, HoldStatus
from app.hospitals.domain import BedType
from app.hospitals.models import BedInventory
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import allow
from app.incidents.domain import Kind, TripStatus
from app.incidents.models import Incident

router = APIRouter(prefix="/hospitals/{hospital_id}", tags=["hospitals"])


async def own_hospital(
    hospital_id: int, user: Annotated[User, Depends(allow(Role.HOSPITAL))]
) -> User:
    if user.hospital_id != hospital_id:
        raise HTTPException(404, "Hospital not found")
    return user


Staff = Annotated[User, Depends(own_hospital)]


class Beds(BaseModel):
    available: int = Field(ge=0, le=10_000)


class IncomingPatient(BaseModel):
    incident_id: int
    severity: int
    kind: Kind
    bed_type: BedType
    status: TripStatus


@router.get("/beds")
async def get_beds(hospital_id: int, _: Staff, session: Db) -> dict[BedType, int]:
    rows = await session.scalars(
        select(BedInventory).where(BedInventory.hospital_id == hospital_id)
    )
    return {BedType(row.bed_type): row.available for row in rows}


@router.put("/beds/{bed_type}")
async def set_beds(
    hospital_id: int, bed_type: BedType, body: Beds, user: Staff, session: Db
) -> Beds:
    """Free beds only: beds already held for a patient are not part of this number."""
    await session.execute(
        insert(BedInventory)
        .values(hospital_id=hospital_id, bed_type=bed_type, available=body.available)
        .on_conflict_do_update(
            index_elements=["hospital_id", "bed_type"], set_={"available": body.available}
        )
    )
    target = f"hospital {hospital_id}: {bed_type} = {body.available}"
    record(session, user.id, "beds.updated", target)
    await session.commit()
    return body


@router.get("/incoming")
async def incoming(hospital_id: int, _: Staff, session: Db) -> list[IncomingPatient]:
    rows = await session.execute(
        select(Incident.id, Incident.severity, Incident.kind, BedHold.bed_type, Incident.status)
        .join(BedHold, BedHold.incident_id == Incident.id)
        .where(BedHold.hospital_id == hospital_id, BedHold.status == HoldStatus.HELD)
        .order_by(Incident.severity, Incident.id)
    )
    return [
        IncomingPatient(
            incident_id=i, severity=s, kind=Kind(k), bed_type=BedType(b), status=TripStatus(t)
        )
        for i, s, k, b, t in rows
    ]
