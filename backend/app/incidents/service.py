from collections.abc import Awaitable, Callable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import record
from app.dispatch.models import AssignmentStatus
from app.dispatch.release import lock_incident, release_bed, release_unit
from app.fleet.domain import UnitStatus
from app.identity.models import User
from app.incidents import repository
from app.incidents.domain import Kind, Severity, TripEvent, TripStatus, next_status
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
) -> Incident:
    """Save once per key, however many copies of the request arrive together.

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
        )
        .on_conflict_do_nothing(index_elements=["caller_id", "idempotency_key"])
        .returning(Incident.id)
    )
    if created is not None and not await within_limit():
        await session.rollback()
        raise TooManyRequests
    await session.commit()
    incident = await repository.by_key(session, caller_id, key)
    assert incident is not None  # noqa: S101 - just inserted, or it already existed
    if incident.request_digest != request_digest:
        raise KeyReused
    return incident


async def cancel(session: AsyncSession, incident_id: int, user: User) -> None:
    incident = await lock_incident(session, incident_id)
    assert incident is not None  # noqa: S101 - the route has already found it
    incident.status = next_status(TripStatus(incident.status), TripEvent.CANCEL)
    await release_unit(session, incident_id, AssignmentStatus.CANCELLED, UnitStatus.AVAILABLE)
    await release_bed(session, incident_id)
    record(session, user.id, "incident.cancelled", f"incident {incident_id}")
    await session.commit()
