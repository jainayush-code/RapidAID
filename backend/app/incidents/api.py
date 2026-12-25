from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.audit.models import record
from app.core.crypto import digest
from app.core.db import Db
from app.core.limits import RateLimiter
from app.hospitals.domain import BedType
from app.identity.domain import Role
from app.identity.security import Caller, CurrentUser, Dispatcher
from app.incidents import repository, service
from app.incidents.domain import Answer, Kind, Severity, TripStatus, bed_needed, triage
from app.incidents.models import Incident
from app.triage.domain import Sign, Source, raised
from app.triage.words import second_opinion

router = APIRouter(prefix="/incidents", tags=["incidents"])
SOS_PER_MINUTE = 5
# Every visitor of a public demo can read what another one typed.
NOT_KEPT = "Notes are not kept in the public demo."


class Sos(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    awake: Answer
    breathing: Answer
    bleeding: Answer
    kind: Kind
    note: str | None = Field(default=None, max_length=500)


class IncidentOut(BaseModel):
    id: int
    status: TripStatus
    severity: int
    kind: Kind
    bed_type: BedType
    latitude: float
    longitude: float
    created_at: datetime
    unit: str | None
    hospital: str | None
    patient_aboard: bool
    replacing: bool
    diverted: bool  # its unit was called back for a P1
    duplicate_of: int | None
    severity_source: Source
    severity_sign: Sign | None


class IncidentPage(BaseModel):
    items: list[IncidentOut]
    next_cursor: int | None


class Reassign(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class ChangeSeverity(Reassign):
    severity: Severity


class Duplicate(BaseModel):
    of: int


class NoteOut(BaseModel):
    note: str | None


def show(trip: repository.TripView) -> IncidentOut:
    fields = {
        name: getattr(trip.incident, name)
        for name in IncidentOut.model_fields.keys() - {"unit", "hospital", "replacing"}
    }
    return IncidentOut(**fields, unit=trip.unit, hospital=trip.hospital, replacing=trip.replacing)


async def find(session: Db, user: CurrentUser, incident_id: int) -> repository.TripView:
    found = await repository.trips(
        session, Incident.id == incident_id, repository.visible_to(user), limit=1
    )
    if not found:
        # The same answer for "missing" and "not yours", so IDs cannot be probed.
        raise HTTPException(404, "Incident not found")
    return found[0]


@router.post("", status_code=202)
async def send_sos(
    body: Sos,
    request: Request,
    user: Caller,
    session: Db,
    idempotency_key: Annotated[str, Header(min_length=16, max_length=100)],
) -> IncidentOut:
    """Saves the request and returns at once. A worker finds the ambulance."""

    async def within_limit() -> bool:
        if user.role != Role.CALLER:
            return True
        limiter: RateLimiter = request.app.state.limiter
        return await limiter.allow(f"sos:{user.id}", SOS_PER_MINUTE, 60, fail_open=True)

    settings = request.app.state.settings
    by_answers = triage(body.awake, body.breathing, body.bleeding, body.kind)
    opinion = second_opinion(body.note)  # takes microseconds and needs no other service
    severity = raised(by_answers, opinion)
    changed = opinion is not None and severity < by_answers
    try:
        incident, created = await service.save_sos(
            session,
            caller_id=user.id,
            key=idempotency_key,
            request_digest=digest(body.model_dump_json()),
            kind=body.kind,
            severity=severity,
            severity_source=Source.WORDS if changed else Source.ANSWERS,
            severity_sign=opinion.sign if opinion and changed else None,
            bed_type=bed_needed(severity, body.bleeding, body.kind),
            latitude=body.latitude,
            longitude=body.longitude,
            note=NOT_KEPT if body.note and settings.demo_password else body.note,
            within_limit=within_limit,
        )
    except service.TooManyRequests:
        raise HTTPException(429, "Too many requests", headers={"Retry-After": "60"}) from None
    except service.KeyReused:
        raise HTTPException(409, "This key was already used for a different request") from None
    if created:  # nothing has happened to it yet, so there is nothing to look up
        return show(repository.TripView(incident, unit=None, hospital=None, replacing=False))
    return show(await find(session, user, incident.id))


@router.get("")
async def list_incidents(
    user: Caller,
    session: Db,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> IncidentPage:
    older = [Incident.id < before] if before is not None else []
    found = await repository.trips(session, repository.visible_to(user), *older, limit=limit + 1)
    page = [show(trip) for trip in found[:limit]]
    return IncidentPage(items=page, next_cursor=page[-1].id if len(found) > limit else None)


@router.get("/{incident_id}")
async def get_incident(incident_id: int, user: Caller, session: Db) -> IncidentOut:
    return show(await find(session, user, incident_id))


@router.post("/{incident_id}/cancel")
async def cancel(incident_id: int, request: Request, user: Caller, session: Db) -> IncidentOut:
    await find(session, user, incident_id)
    driver_id = await service.cancel(session, incident_id, user)
    await request.app.state.live.trip_changed(driver_id)
    return show(await find(session, user, incident_id))


@router.post("/{incident_id}/reassign")
async def reassign(
    incident_id: int, body: Reassign, request: Request, user: Dispatcher, session: Db
) -> IncidentOut:
    """Take the current unit off this trip. The dispatcher program picks another at once."""
    await find(session, user, incident_id)
    driver_id = await service.reassign(session, incident_id, user, body.reason)
    await request.app.state.live.trip_changed(driver_id)
    return show(await find(session, user, incident_id))


@router.put("/{incident_id}/severity")
async def change_severity(
    incident_id: int, body: ChangeSeverity, request: Request, user: Dispatcher, session: Db
) -> IncidentOut:
    """A dispatcher knows more than any rule, and may also lower it."""
    await find(session, user, incident_id)
    driver_id = await service.change_severity(
        session, incident_id, user, body.severity, body.reason
    )
    await request.app.state.live.trip_changed(driver_id)
    return show(await find(session, user, incident_id))


@router.post("/{incident_id}/duplicate")
async def close_as_duplicate(
    incident_id: int, body: Duplicate, request: Request, user: Dispatcher, session: Db
) -> IncidentOut:
    """This case is about the same patient as another one, which stays open."""
    await find(session, user, incident_id)
    driver_id = await service.close_as_duplicate(session, incident_id, body.of, user)
    await request.app.state.live.trip_changed(driver_id)
    return show(await find(session, user, incident_id))


@router.post("/{incident_id}/not-duplicate")
async def not_a_duplicate(incident_id: int, user: Caller, session: Db) -> IncidentOut:
    """The caller may say so too: nobody may lose help because two calls looked alike."""
    await find(session, user, incident_id)
    await service.not_a_duplicate(session, incident_id, user)
    return show(await find(session, user, incident_id))


@router.get("/{incident_id}/note")
async def read_note(incident_id: int, user: CurrentUser, session: Db) -> NoteOut:
    incident = await session.get(Incident, incident_id)
    if incident is None or not await repository.may_read_note(session, user, incident):
        raise HTTPException(404, "Incident not found")
    if incident.caller_id != user.id:
        record(session, user.id, "note.read", f"incident {incident_id}")
        await session.commit()
    return NoteOut(note=incident.note)
