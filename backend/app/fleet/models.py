from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.fleet.domain import UnitStatus


class Ambulance(Base):
    __tablename__ = "ambulances"
    id: Mapped[int] = mapped_column(primary_key=True)
    registration: Mapped[str] = mapped_column(Text)
    equipment: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=UnitStatus.OFFLINE)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
