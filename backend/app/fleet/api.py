from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from app.core.db import Db
from app.fleet.domain import Equipment, UnitStatus
from app.fleet.models import Ambulance
from app.identity.security import Driver

router = APIRouter(prefix="/ambulances/mine", tags=["fleet"])


class UnitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    registration: str
    equipment: Equipment
    status: UnitStatus
    driver_id: int | None
    latitude: float | None
    longitude: float | None


class Position(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class Shift(Position):
    online: bool


@router.get("")
async def my_unit(user: Driver, session: Db) -> UnitOut:
    unit = await session.scalar(select(Ambulance).where(Ambulance.driver_id == user.id))
    if unit is None:
        raise HTTPException(404, "No ambulance is assigned to you")
    return UnitOut.model_validate(unit)


@router.post("/position", status_code=204)
async def report_position(body: Position, user: Driver, session: Db) -> None:
    """Sent every few seconds. Dispatch ignores units it has not heard from lately."""
    updated = await session.execute(
        update(Ambulance)
        .where(Ambulance.driver_id == user.id)
        .values(**body.model_dump(), last_seen_at=datetime.now(UTC))
        .returning(Ambulance.id)
    )
    if updated.first() is None:
        raise HTTPException(404, "No ambulance is assigned to you")
    await session.commit()


@router.patch("")
async def change_shift(body: Shift, user: Driver, session: Db) -> UnitOut:
    # Locked, so a unit cannot go offline in the same moment it is being booked.
    unit = await session.scalar(
        select(Ambulance).where(Ambulance.driver_id == user.id).with_for_update()
    )
    if unit is None:
        raise HTTPException(404, "No ambulance is assigned to you")
    if unit.status == UnitStatus.BUSY:
        raise HTTPException(409, "Finish or reject your current trip first")
    unit.status = UnitStatus.AVAILABLE if body.online else UnitStatus.OFFLINE
    unit.latitude, unit.longitude = body.latitude, body.longitude
    unit.last_seen_at = datetime.now(UTC)
    await session.commit()
    return UnitOut.model_validate(unit)
