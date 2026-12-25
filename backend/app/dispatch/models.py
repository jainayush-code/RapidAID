from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class AssignmentStatus(StrEnum):
    OFFERED = "offered"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    FAILED = "failed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    DIVERTED = "diverted"  # called back for a P1


ACTIVE = (AssignmentStatus.OFFERED, AssignmentStatus.ACCEPTED)


class HoldStatus(StrEnum):
    HELD = "held"
    USED = "used"
    RELEASED = "released"


class Assignment(Base):
    __tablename__ = "assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    ambulance_id: Mapped[int] = mapped_column(ForeignKey("ambulances.id"))
    status: Mapped[str] = mapped_column(Text, default=AssignmentStatus.OFFERED)
    offer_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BedHold(Base):
    __tablename__ = "bed_holds"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"))
    bed_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=HoldStatus.HELD)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DispatchDecision(Base):
    __tablename__ = "dispatch_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    ambulance_id: Mapped[int] = mapped_column(ForeignKey("ambulances.id"))
    assignment_id: Mapped[int | None] = mapped_column(ForeignKey("assignments.id"))
    strategy: Mapped[str] = mapped_column(Text)
    reasons: Mapped[list[str]] = mapped_column(JSONB)
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CityMode(Base):
    """One row for the whole city. In surge mode the queue is matched as a batch."""

    __tablename__ = "city_mode"
    id: Mapped[int] = mapped_column(primary_key=True)
    surge: Mapped[bool]
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


async def surge_is_on(session: AsyncSession) -> bool:
    return bool(await session.scalar(select(CityMode.surge)))
