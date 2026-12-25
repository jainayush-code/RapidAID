"""Setup work for administrators. Every change is written to the audit log."""

from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.audit.models import AuditEntry, record
from app.core.db import Base, Db
from app.fleet.api import UnitOut
from app.fleet.domain import Equipment
from app.fleet.models import Ambulance
from app.hospitals.models import Hospital
from app.identity.api import UserOut
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import Admin, hash_password

router = APIRouter(prefix="/admin", tags=["admin"])


class NewUser(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    role: Role
    hospital_id: int | None = None

    @model_validator(mode="after")
    def only_hospital_staff_have_a_hospital(self) -> Self:
        if (self.role == Role.HOSPITAL) != (self.hospital_id is not None):
            raise ValueError("hospital_id is for hospital staff, and they must have one")
        return self


class NewHospital(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    specialties: list[str] = Field(default=[], max_length=20)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class HospitalOut(NewHospital):
    model_config = ConfigDict(from_attributes=True)
    id: int


class NewUnit(BaseModel):
    registration: str = Field(min_length=1, max_length=20)
    equipment: Equipment
    driver_id: int | None = None


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    at: datetime
    actor_id: int | None
    action: str
    target: str


async def save(session: Db, admin: User, row: Base, action: str, target: str) -> None:
    session.add(row)
    record(session, admin.id, action, target)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "Already in use, or it refers to something missing") from None


@router.get("/users")
async def list_users(_: Admin, session: Db) -> list[UserOut]:
    rows = await session.scalars(select(User).order_by(User.id.desc()).limit(200))
    return [UserOut.model_validate(row) for row in rows]


@router.post("/users", status_code=201)
async def create_user(body: NewUser, admin: Admin, session: Db) -> UserOut:
    user = User(
        email=body.email.lower(),
        password_hash=await hash_password(body.password),
        role=body.role,
        hospital_id=body.hospital_id,
    )
    await save(session, admin, user, "user.created", f"{user.email} as {body.role}")
    return UserOut.model_validate(user)


@router.get("/hospitals")
async def list_hospitals(_: Admin, session: Db) -> list[HospitalOut]:
    rows = await session.scalars(select(Hospital).order_by(Hospital.name).limit(200))
    return [HospitalOut.model_validate(row) for row in rows]


@router.post("/hospitals", status_code=201)
async def create_hospital(body: NewHospital, admin: Admin, session: Db) -> HospitalOut:
    hospital = Hospital(**body.model_dump())
    await save(session, admin, hospital, "hospital.created", body.name)
    return HospitalOut.model_validate(hospital)


@router.get("/ambulances")
async def list_units(_: Admin, session: Db) -> list[UnitOut]:
    rows = await session.scalars(select(Ambulance).order_by(Ambulance.registration).limit(200))
    return [UnitOut.model_validate(row) for row in rows]


@router.post("/ambulances", status_code=201)
async def create_unit(body: NewUnit, admin: Admin, session: Db) -> UnitOut:
    if body.driver_id is not None:
        driver = await session.get(User, body.driver_id)
        if driver is None or driver.role != Role.DRIVER:
            raise HTTPException(409, "driver_id must belong to a driver")
    unit = Ambulance(**body.model_dump())
    await save(session, admin, unit, "ambulance.created", body.registration)
    return UnitOut.model_validate(unit)


@router.get("/audit-log")
async def read_audit_log(
    _: Admin,
    session: Db,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AuditOut]:
    query = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
    if before is not None:
        query = query.where(AuditEntry.id < before)
    return [AuditOut.model_validate(row) for row in await session.scalars(query)]
