"""Saves an event in the same transaction as the change it describes.

Either both are saved or neither is, so an event can be late but never missing or false.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.telemetry import current_traceparent
from app.events.schema import VERSION, EventType, Payload
from app.incidents.domain import TripStatus

if TYPE_CHECKING:
    from app.incidents.models import Incident


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[UUID]
    incident_id: Mapped[int]
    type: Mapped[str] = mapped_column(Text)
    version: Mapped[int]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    traceparent: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def emit(
    session: AsyncSession,
    incident: "Incident",
    event: EventType,
    *,
    unit: str | None = None,
    hospital_id: int | None = None,
    trip_status: TripStatus | None = None,
    reason: str | None = None,
) -> None:
    payload = Payload(
        caller_id=incident.caller_id,
        severity=incident.severity,
        kind=incident.kind,
        bed_type=incident.bed_type,
        unit=unit,
        hospital_id=hospital_id,
        trip_status=trip_status,
        reason=reason,
    )
    session.add(
        OutboxEvent(
            event_id=uuid4(),
            incident_id=incident.id,
            type=event,
            version=VERSION,
            occurred_at=datetime.now(UTC),
            payload=payload.model_dump(mode="json", exclude_none=True),
            # Outside a request, continue the trace that began with the caller's click.
            traceparent=current_traceparent() or incident.traceparent,
        )
    )
