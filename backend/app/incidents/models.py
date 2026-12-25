from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, SmallInteger, Text, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.core.db import Base
from app.incidents.domain import TripStatus


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    caller_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str] = mapped_column(Text)
    request_digest: Mapped[str] = mapped_column(Text)
    severity: Mapped[int] = mapped_column(SmallInteger)
    kind: Mapped[str] = mapped_column(Text)
    bed_type: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(EncryptedText)
    status: Mapped[str] = mapped_column(Text, default=TripStatus.REQUESTED)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    waiting_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    patient_aboard: Mapped[bool] = mapped_column(default=False, server_default=false())
    traceparent: Mapped[str | None] = mapped_column(Text)
    severity_source: Mapped[str] = mapped_column(Text, default="answers")
    severity_sign: Mapped[str | None] = mapped_column(Text)
    model_asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    diverted: Mapped[bool] = mapped_column(default=False, server_default=false())
    duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("incidents.id"))
    duplicates_checked: Mapped[bool] = mapped_column(default=False, server_default=false())
    latitude: Mapped[float]
    longitude: Mapped[float]
