from collections.abc import Awaitable, Callable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import record
from app.core.telemetry import current_traceparent
from app.dispatch.models import AssignmentStatus
from app.dispatch.release import lock_incident, release_bed, release_unit
from app.dispatch.trips import replace_unit
from app.events.outbox import emit
from app.events.schema import EventType
from app.fleet.domain import UnitStatus
from app.identity.domain import Role
from app.identity.models import User
from app.incidents import repository
from app.incidents.domain import Kind, MoveNotAllowed, Severity, TripEvent, TripStatus, next_status
from app.incidents.models import Incident


class TooManyRequests(Exception):
    pass


class KeyReused(Exception):
    """The same idempotency key arrived with a different request."""


async def save_sos(
    session: AsyncSession,
    caller_id: int,
    key: str,
    request_digest: str,
    kind: Kind,
    severity: Severity,
    bed_type: str,
    latitude: float,
    longitude: float,
    note: str | None,
    within_limit: Callable[[], Awaitable[bool]],
) -> tuple[Incident, bool]:
    """The incident, and whether this request is the one that created it.

    Save once per key, however many copies of the request arrive together.

    Copies wait here for the first one to finish. Only the copy that creates the incident
    counts towards the limit, so a retry is never refused.
    """
    created = await session.scalar(
        insert(Incident)
        .values(
            caller_id=caller_id,
            idempotency_key=key,
            request_digest=request_digest,
            kind=kind,
            severity=severity,
            bed_type=bed_type,
            latitude=latitude,
            longitude=longitude,
            note=note,
            traceparent=current_traceparent(),
        )
        .on_conflict_do_nothing(index_elements=["caller_id", "idempotency_key"])
        .returning(Incident)
    )
    if created is not None and not await within_limit():
        await session.rollback()
        raise TooManyRequests
    if created is not None:
        emit(session, created, EventType.INCIDENT_REQUESTED)
    await session.commit()
    if created is not None:
        return created, True
    incident = await repository.by_key(session, caller_id, key)
    assert incident is not None  # noqa: S101 - it already existed
    if incident.request_digest != request_digest:
        raise KeyReused
    return incident, False


async def reassign(session: AsyncSession, incident_id: int, user: User, reason: str) -> int | None:
    """Returns the driver whose trip this was."""
    incident = await lock_incident(session, incident_id)
    assert incident is not None  # noqa: S101 - the route has already found it
    unit = await replace_unit(session, incident, TripEvent.REASSIGN, UnitStatus.AVAILABLE)
    emit(
        session,
        incident,
        EventType.TRIP_REASSIGNED,
        unit=unit.registration if unit else None,
        reason="dispatcher",
    )
    record(session, user.id, "incident.reassigned", f"incident {incident_id}: {reason}")
    await session.commit()
    return unit.driver_id if unit else None


async def cancel(session: AsyncSession, incident_id: int, user: User) -> int | None:
    """Returns the driver whose trip this was, if any."""
    incident = await lock_incident(session, incident_id)
    assert incident is not None  # noqa: S101 - the route has already found it
    # A patient inside a stopped ambulance must not lose the replacement by a wrong tap.
    # A dispatcher may still close the case, for example if someone else took them.
    if incident.patient_aboard and user.role != Role.DISPATCHER:
        raise MoveNotAllowed(TripStatus.TO_HOSPITAL, TripEvent.CANCEL)
    incident.status = next_status(TripStatus(incident.status), TripEvent.CANCEL)
    unit = await release_unit(
        session, incident_id, AssignmentStatus.CANCELLED, UnitStatus.AVAILABLE
    )
    emit(session, incident, EventType.INCIDENT_CANCELLED)
    await release_bed(session, incident)
    record(session, user.id, "incident.cancelled", f"incident {incident_id}")
    await session.commit()
    return unit.driver_id if unit else None
