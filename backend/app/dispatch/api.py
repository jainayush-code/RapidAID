from datetime import UTC, datetime
from enum import StrEnum

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import and_, select

from app.audit.models import record
from app.core.db import Db
from app.dispatch import trips
from app.dispatch.alerts import acknowledge
from app.dispatch.models import (
    ACTIVE,
    Assignment,
    AssignmentStatus,
    BedHold,
    CityMode,
    HoldStatus,
)
from app.dispatch.models import DispatchDecision as Decision
from app.fleet.api import Position
from app.fleet.domain import Equipment
from app.fleet.models import Ambulance
from app.hospitals.models import Hospital
from app.identity.security import Dispatcher, Driver
from app.incidents.domain import Kind, TripEvent, TripStatus
from app.incidents.models import Incident

router = APIRouter(tags=["dispatch"])


class Destination(BaseModel):
    name: str
    latitude: float
    longitude: float


class Trip(BaseModel):
    id: int
    incident_id: int
    status: TripStatus
    severity: int
    kind: Kind
    latitude: float
    longitude: float
    # Seconds, not a time, so a wrong clock on the driver's phone does not matter.
    called_back: bool  # taken off another trip for this P1
    patient_aboard: bool  # collect the patient from another ambulance
    seconds_to_answer: float | None
    travel_seconds: float | None  # to the patient, as measured when the unit was chosen
    hospital: Destination | None


class Step(StrEnum):
    ARRIVE = "arrive"
    DEPART = "depart"
    COMPLETE = "complete"


class Advance(BaseModel):
    # The step is named, so tapping a button twice cannot skip one.
    step: Step


class Considered(BaseModel):
    unit: str
    equipment: Equipment
    travel_seconds: float
    note: str


class DecisionOut(BaseModel):
    unit: str
    outcome: AssignmentStatus | None
    considered: list[Considered]
    strategy: str
    reasons: list[str]
    created_at: datetime


async def current_trip(session: Db, driver_id: int) -> Trip | None:
    row = (
        await session.execute(
            select(Assignment, Incident, Hospital)
            .join(Ambulance, Ambulance.id == Assignment.ambulance_id)
            .join(Incident, Incident.id == Assignment.incident_id)
            .outerjoin(
                BedHold,
                and_(BedHold.incident_id == Incident.id, BedHold.status == HoldStatus.HELD),
            )
            .outerjoin(Hospital, Hospital.id == BedHold.hospital_id)
            .where(Ambulance.driver_id == driver_id, Assignment.status.in_(ACTIVE))
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        return None
    assignment, incident, hospital = row
    decision = await session.scalar(
        select(Decision)
        .where(
            Decision.incident_id == incident.id, Decision.ambulance_id == assignment.ambulance_id
        )
        .order_by(Decision.id.desc())
        .limit(1)
    )
    considered = decision.candidates if decision else []
    travel = [
        c["travel_seconds"] for c in considered if c["ambulance_id"] == assignment.ambulance_id
    ]
    left = None
    if assignment.status == AssignmentStatus.OFFERED:
        left = max(0.0, (assignment.offer_expires_at - datetime.now(UTC)).total_seconds())
    return Trip(
        id=assignment.id,
        incident_id=incident.id,
        status=incident.status,
        severity=incident.severity,
        kind=incident.kind,
        latitude=incident.latitude,
        longitude=incident.longitude,
        called_back=decision is not None and decision.strategy == "diversion",
        patient_aboard=incident.patient_aboard,
        seconds_to_answer=left,
        travel_seconds=travel[0] if travel else None,
        hospital=Destination(
            name=hospital.name, latitude=hospital.latitude, longitude=hospital.longitude
        )
        if hospital
        else None,
    )


async def lock_trip(session: Db, trip_id: int, driver_id: int) -> tuple[Incident, Assignment]:
    found = await trips.lock_trip(session, trip_id, driver_id)
    if found is None:
        raise HTTPException(404, "Trip not found")
    return found


@router.get("/trips/current")
async def get_current_trip(user: Driver, session: Db) -> Trip | None:
    """The driver's open offer or trip. Also how a driver recovers after losing signal."""
    return await current_trip(session, user.id)


@router.post("/trips/{trip_id}/accept")
async def accept(trip_id: int, user: Driver, session: Db) -> Trip | None:
    incident, assignment = await lock_trip(session, trip_id, user.id)
    await trips.accept(session, incident, assignment)
    await session.commit()
    return await current_trip(session, user.id)


@router.post("/trips/{trip_id}/reject", status_code=204)
async def reject(trip_id: int, user: Driver, session: Db) -> None:
    incident, _ = await lock_trip(session, trip_id, user.id)
    await trips.reject(session, incident)
    await session.commit()


@router.post("/trips/{trip_id}/advance")
async def advance(trip_id: int, body: Advance, user: Driver, session: Db) -> Trip | None:
    """Returns the trip, or null once it is complete."""
    incident, _ = await lock_trip(session, trip_id, user.id)
    await trips.advance(session, incident, TripEvent(body.step))
    await session.commit()
    return await current_trip(session, user.id)


@router.post("/trips/{trip_id}/breakdown", status_code=204)
async def breakdown(
    trip_id: int, body: Position, user: Driver, session: Db, request: Request
) -> None:
    """The unit cannot go on. The patient goes back to the front of the queue for another."""
    incident, assignment = await lock_trip(session, trip_id, user.id)
    await trips.break_down(session, incident, assignment, (body.latitude, body.longitude))
    record(session, user.id, "unit.broke_down", f"incident {incident.id}")
    await session.commit()
    await request.app.state.live.trip_changed(user.id)


class Mode(BaseModel):
    surge: bool


@router.put("/city/mode")
async def change_mode(body: Mode, user: Dispatcher, session: Db) -> Mode:
    """Surge mode matches the whole queue together. It applies from the next round."""
    mode = await session.get_one(CityMode, 1, with_for_update=True)
    if mode.surge != body.surge:
        mode.surge, mode.changed_at = body.surge, datetime.now(UTC)
        record(session, user.id, "surge.on" if body.surge else "surge.off", "city")
    await session.commit()
    return body


@router.post("/alerts/{alert_id}/acknowledge", status_code=204)
async def acknowledge_alert(alert_id: int, user: Dispatcher, session: Db) -> None:
    """Tells other dispatchers that someone is on it. It closes when the cause is gone."""
    if not await acknowledge(session, alert_id):
        raise HTTPException(404, "This alert is already closed")
    record(session, user.id, "alert.acknowledged", f"alert {alert_id}")
    await session.commit()


@router.get("/incidents/{incident_id}/decisions")
async def decisions(incident_id: int, _: Dispatcher, session: Db) -> list[DecisionOut]:
    """Why each unit was chosen, newest first."""
    rows = (
        await session.execute(
            select(Decision, Ambulance.registration, Assignment.status)
            .join(Ambulance, Ambulance.id == Decision.ambulance_id)
            .outerjoin(Assignment, Assignment.id == Decision.assignment_id)
            .where(Decision.incident_id == incident_id)
            .order_by(Decision.id.desc())
        )
    ).all()
    mentioned = {c["ambulance_id"] for decision, _, _ in rows for c in decision.candidates}
    names = {
        unit_id: name
        for unit_id, name in await session.execute(
            select(Ambulance.id, Ambulance.registration).where(Ambulance.id.in_(mentioned))
        )
    }
    return [
        DecisionOut(
            unit=unit,
            outcome=outcome,
            strategy=decision.strategy,
            reasons=decision.reasons,
            created_at=decision.created_at,
            considered=[
                Considered(
                    unit=names.get(c["ambulance_id"], "Removed unit"),
                    equipment=c["equipment"],
                    travel_seconds=c["travel_seconds"],
                    note=c.get("note", ""),
                )
                for c in sorted(decision.candidates, key=lambda c: c["travel_seconds"])
            ],
        )
        for decision, unit, outcome in rows
    ]
