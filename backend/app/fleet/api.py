from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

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


class Shift(BaseModel):
    online: bool
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


@router.get("")
async def my_unit(user: Driver, session: Db) -> UnitOut:
    unit = await session.scalar(select(Ambulance).where(Ambulance.driver_id == user.id))
    if unit is None:
        raise HTTPException(404, "No ambulance is assigned to you")
    return UnitOut.model_validate(unit)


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
