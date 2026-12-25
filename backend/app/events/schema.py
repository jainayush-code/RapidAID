"""What an event looks like. This is a contract: programs we have not written yet rely on it.

Adding an optional field is safe. Anything else needs a new version number.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.hospitals.domain import BedType
from app.incidents.domain import Kind, TripStatus

TOPIC = "incident-events.v1"
DEAD_LETTERS = "incident-events.dlq"
VERSION = 1


class EventType(StrEnum):
    INCIDENT_REQUESTED = "incident.requested"
    OFFER_CREATED = "offer.created"
    OFFER_REJECTED = "offer.rejected"
    OFFER_EXPIRED = "offer.expired"
    ASSIGNMENT_ACCEPTED = "assignment.accepted"
    TRIP_ADVANCED = "trip.advanced"
    TRIP_REASSIGNED = "trip.reassigned"
    BED_HELD = "bed.held"
    BED_RELEASED = "bed.released"
    INCIDENT_COMPLETED = "incident.completed"
    INCIDENT_CANCELLED = "incident.cancelled"
    INCIDENT_ESCALATED = "incident.escalated"


class Payload(BaseModel):
    """Numbers and codes only. Never a name, an email, a place or a medical note."""

    caller_id: int
    severity: int
    kind: Kind
    bed_type: BedType
    unit: str | None = None
    hospital_id: int | None = None
    trip_status: TripStatus | None = None
    reason: str | None = None  # a code such as "breakdown", never free text


class Event(BaseModel):
    event_id: UUID
    type: EventType
    version: Literal[1]
    incident_id: int
    occurred_at: datetime
    payload: Payload
