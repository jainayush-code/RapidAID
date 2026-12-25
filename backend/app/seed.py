"""Fills an empty database with one invented city. Does nothing if users exist.

Run with: python -m app.seed
"""

import asyncio
import os
import random

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.models  # noqa: F401 - see that file
from app.core.config import get_settings
from app.fleet.domain import Equipment
from app.fleet.models import Ambulance
from app.hospitals.domain import BedType
from app.hospitals.models import BedInventory, Hospital
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import hash_password

CENTRE = (26.91, 75.79)
UNITS = 20
HOSPITALS = [
    ("City General (demo)", 0.00, 0.01, ["cardiac", "trauma"], (20, 6, 4)),
    ("Northside (demo)", 0.05, -0.01, ["trauma"], (12, 4, 2)),
    ("Lakeview (demo)", -0.04, 0.05, ["cardiac"], (10, 2, 3)),
    ("West End (demo)", -0.01, -0.06, [], (15, 2, 1)),
]

STAFF = ["hospital", "hospital2", "hospital3", "hospital4"]


async def seed(session: AsyncSession, password: str, admin_password: str | None = None) -> bool:
    """Give the administrator a password of their own where everyone knows the other one."""
    if await session.scalar(select(func.count()).select_from(User)):
        return False
    spread = random.Random(1)  # noqa: S311 - the same city every time, not a secret
    password_hash = await hash_password(password)

    def account(name: str, role: Role, hospital_id: int | None = None) -> User:
        return User(
            email=f"{name}@example.com",
            password_hash=password_hash,
            role=role,
            hospital_id=hospital_id,
        )

    hospitals = [
        Hospital(name=n, latitude=CENTRE[0] + y, longitude=CENTRE[1] + x, specialties=s)
        for n, y, x, s, _ in HOSPITALS
    ]
    drivers = [account(f"driver{n}", Role.DRIVER) for n in range(1, UNITS + 1)]
    people = [account(role, role) for role in (Role.CALLER, Role.DISPATCHER, Role.ADMIN)]
    if admin_password:
        people[-1].password_hash = await hash_password(admin_password)
    session.add_all([*hospitals, *drivers, *people])
    await session.flush()

    for hospital, (*_, beds) in zip(hospitals, HOSPITALS, strict=True):
        for bed_type, available in zip(BedType, beds, strict=True):
            session.add(
                BedInventory(hospital_id=hospital.id, bed_type=bed_type, available=available)
            )
    for name, hospital in zip(STAFF, hospitals, strict=True):
        session.add(account(name, Role.HOSPITAL, hospital.id))
    # Units start offline: only a driver who signs in and goes online gets offers.
    for n, driver in enumerate(drivers, 1):
        session.add(
            Ambulance(
                registration=f"A-{n:02}",
                equipment=Equipment.ADVANCED if n % 3 == 0 else Equipment.BASIC,
                driver_id=driver.id,
                latitude=CENTRE[0] + spread.uniform(-0.08, 0.08),
                longitude=CENTRE[1] + spread.uniform(-0.08, 0.08),
            )
        )
    await session.commit()
    return True


async def main() -> None:
    settings = get_settings()
    admin_password = os.environ.get("ADMIN_PASSWORD")
    if settings.environment == "production" and not (settings.demo_password and admin_password):
        raise SystemExit("In production, set DEMO_PASSWORD and ADMIN_PASSWORD to allow a demo city")
    password = (
        settings.demo_password.get_secret_value()
        if settings.demo_password
        else os.environ["SEED_PASSWORD"]
    )
    engine = create_async_engine(str(settings.database_url))
    async with AsyncSession(engine) as session:
        added = await seed(session, password, admin_password)
    await engine.dispose()
    print("demo city added" if added else "database already has users, nothing added")


if __name__ == "__main__":
    asyncio.run(main())
