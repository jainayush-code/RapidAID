from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import record
from app.core.telemetry import current_traceparent
from app.dispatch.models import ACTIVE, Assignment, AssignmentStatus
from app.dispatch.release import held_bed, lock_incident, release_bed, release_unit
from app.dispatch.trips import replace_unit
from app.events.outbox import emit
from app.events.schema import EventType
from app.fleet.domain import UnitStatus
from app.fleet.models import Ambulance
from app.hospitals.domain import BedType
from app.identity.domain import Role
from app.identity.models import User
from app.incidents import repository
from app.incidents.domain import Kind, MoveNotAllowed, Severity, TripEvent, TripStatus, next_status
from app.incidents.duplicates import DuplicateSuggestion
from app.incidents.models import Incident
from app.triage.domain import Opinion, Sign, Source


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
    severity_source: Source,
    severity_sign: Sign | None,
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
            severity_source=severity_source,
            severity_sign=severity_sign,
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


NOT_AT_THE_PATIENT = (TripStatus.REQUESTED, TripStatus.OFFERED, TripStatus.ACCEPTED)
REOPEN_WITHIN = timedelta(hours=2)


class NotPossible(Exception):
    """The cases have changed since the screen was drawn, or never fitted together."""


def set_severity(
    session: AsyncSession, incident: Incident, severity: Severity, source: Source, sign: Sign | None
) -> None:
    more_serious = severity < incident.severity
    incident.severity = severity
    incident.severity_source, incident.severity_sign = source, sign
    if more_serious:
        emit(session, incident, EventType.INCIDENT_ESCALATED, reason=f"severity_{source}")


async def raise_severity(session: AsyncSession, incident_id: int, opinion: Opinion) -> int | None:
    """What a language model may do: make a case more serious, as long as no crew is with the
    patient. Returns the driver to tell, if any. The caller commits."""
    incident = await lock_incident(session, incident_id)
    if (
        incident is None
        or incident.status not in NOT_AT_THE_PATIENT
        # A person has looked at it. The model does not overrule them.
        or incident.severity_source == Source.DISPATCHER
        or opinion.severity >= incident.severity
    ):
        return None
    set_severity(session, incident, opinion.severity, Source.MODEL, opinion.sign)
    # A bed that is already held stays: a general bed is better than none.
    if (
        incident.severity == Severity.P1
        and incident.bed_type == BedType.GENERAL
        and await held_bed(session, incident.id) is None
    ):
        incident.bed_type = BedType.ICU
    return await driver_of(session, incident.id)


async def change_severity(
    session: AsyncSession, incident_id: int, user: User, severity: Severity, reason: str
) -> int | None:
    """A dispatcher may raise or lower it. Returns the driver to tell, if any."""
    incident = await lock_incident(session, incident_id)
    assert incident is not None  # noqa: S101 - the route has already found it
    if incident.status in (TripStatus.COMPLETED, TripStatus.CANCELLED):
        raise NotPossible
    before = incident.severity
    set_severity(session, incident, severity, Source.DISPATCHER, None)
    target = f"incident {incident_id}: P{before} to P{severity}, {reason}"
    record(session, user.id, "incident.severity_changed", target)
    driver_id = await driver_of(session, incident_id)
    await session.commit()
    return driver_id


async def driver_of(session: AsyncSession, incident_id: int) -> int | None:
    return await session.scalar(
        select(Ambulance.driver_id)
        .join(Assignment, Assignment.ambulance_id == Ambulance.id)
        .where(Assignment.incident_id == incident_id, Assignment.status.in_(ACTIVE))
    )


async def close_as_duplicate(
    session: AsyncSession, incident_id: int, other_id: int, user: User
) -> int | None:
    """Close this case because `other_id` is about the same patient. Its unit and bed become
    free. Returns the driver whose trip this was, if any."""
    if incident_id == other_id:
        raise NotPossible
    # Always in the same order, so that two people linking the same pair cannot block each other.
    locked = {one: await lock_incident(session, one) for one in sorted((incident_id, other_id))}
    incident, other = locked[incident_id], locked[other_id]
    if (
        incident is None
        or other is None
        or incident.status not in NOT_AT_THE_PATIENT
        or incident.patient_aboard
        or other.status in (TripStatus.COMPLETED, TripStatus.CANCELLED)
    ):
        raise NotPossible
    incident.status = next_status(TripStatus(incident.status), TripEvent.CANCEL)
    incident.duplicate_of = other_id
    unit = await release_unit(
        session, incident_id, AssignmentStatus.CANCELLED, UnitStatus.AVAILABLE
    )
    emit(session, incident, EventType.INCIDENT_CANCELLED, reason="duplicate")
    await release_bed(session, incident)
    if incident.severity < other.severity:  # one of the two callers saw something worse
        set_severity(
            session,
            other,
            Severity(incident.severity),
            Source(incident.severity_source),
            Sign(incident.severity_sign) if incident.severity_sign else None,
        )
    record(session, user.id, "incident.duplicate", f"incident {incident_id} of {other_id}")
    await session.commit()
    return unit.driver_id if unit else None


async def not_a_duplicate(session: AsyncSession, incident_id: int, user: User) -> None:
    """Drop the suggestion. If the case was already closed as a duplicate, open it again, with
    its place in the queue."""
    incident = await lock_incident(session, incident_id)
    assert incident is not None  # noqa: S101 - the route has already found it
    now = datetime.now(UTC)
    suggestion = await session.get(DuplicateSuggestion, incident_id)
    if suggestion:
        suggestion.dismissed_at = now
    if incident.duplicate_of is not None:
        if now - incident.created_at > REOPEN_WITHIN:
            raise NotPossible
        incident.status = next_status(TripStatus(incident.status), TripEvent.REOPEN)
        incident.duplicate_of = None
        incident.waiting_since = incident.next_attempt_at = now
        emit(session, incident, EventType.INCIDENT_ESCALATED, reason="reopened")
    elif suggestion is None:
        raise NotPossible
    record(session, user.id, "incident.not_duplicate", f"incident {incident_id}")
    await session.commit()
