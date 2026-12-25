from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class TripEvent(Base):
    __tablename__ = "trip_events"
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    incident_id: Mapped[int]
    type: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    severity: Mapped[int]
    trip_status: Mapped[str | None] = mapped_column(Text)


class AnalyticsOffset(Base):
    __tablename__ = "analytics_offsets"
    partition: Mapped[int] = mapped_column(primary_key=True)
    next_offset: Mapped[int]
