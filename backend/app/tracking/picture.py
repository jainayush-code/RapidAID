"""The whole city once a second: read once, then shared with everyone who is watching."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.dispatch.alerts import AlertKind
from app.dispatch.models import ACTIVE, Alert, Assignment, BedHold, HoldStatus, surge_is_on
from app.fleet.domain import Equipment, UnitStatus
from app.fleet.models import Ambulance
from app.hospitals.models import Hospital
from app.incidents.domain import Kind, TripStatus
from app.incidents.duplicates import DuplicateSuggestion
from app.incidents.models import Incident
from app.tracking.positions import Fix
from app.triage.domain import Sign, Source

FINISHED = (TripStatus.COMPLETED, TripStatus.CANCELLED)
# A unit that has been silent this long is shown as out of contact, not as moving.
QUIET_AFTER_SECONDS = 30
# Only what is shown, as plain rows. Loading whole objects is slower, and for each
# incident it also decrypted a medical note that nobody here may see.
INCIDENT = (
    Incident.id,
    Incident.caller_id,
    Incident.severity,
    Incident.kind,
    Incident.status,
    Incident.latitude,
    Incident.longitude,
    Incident.waiting_since,
    Incident.created_at,
    Incident.patient_aboard,
    Incident.severity_source,
    Incident.severity_sign,
    Incident.diverted,
)
UNIT = (
    Ambulance.id,
    Ambulance.registration,
    Ambulance.equipment,
    Ambulance.status,
    Ambulance.latitude,
    Ambulance.longitude,
    Ambulance.last_seen_at,
)


class LiveUnit(BaseModel):
    id: int
    registration: str
    equipment: Equipment
    status: UnitStatus
    latitude: float
    longitude: float
    seen_seconds_ago: int
    incident_id: int | None


class LiveIncident(BaseModel):
    id: int
    severity: int
    kind: Kind
    status: TripStatus
    latitude: float
    longitude: float
    waiting_since: datetime
    created_at: datetime
    patient_aboard: bool
    unit_id: int | None
    unit: str | None
    hospital_id: int | None
    hospital: str | None
    eta_seconds: int | None  # to the patient, then to the hospital
    severity_source: Source
    severity_sign: Sign | None
    diverted: bool
    maybe_duplicate_of: int | None  # for staff only


class LiveHospital(BaseModel):
    id: int
    name: str
    latitude: float
    longitude: float


class LiveAlert(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    incident_id: int
    kind: AlertKind
    created_at: datetime
    acknowledged_at: datetime | None


class LivePicture(BaseModel):
    """What the server sends over /ws/live every second."""

    at: datetime
    surge: bool
    units: list[LiveUnit]
    incidents: list[LiveIncident]
    hospitals: list[LiveHospital]
    alerts: list[LiveAlert]


@dataclass(frozen=True)
class City:
    picture: LivePicture
    callers: Mapping[int, int]  # incident id to caller id, never sent to anyone

    def for_caller(self, caller_id: int) -> LivePicture:
        """Only this caller's own incidents, their units and their hospitals."""
        own = [i for i in self.picture.incidents if self.callers[i.id] == caller_id]
        units = {i.unit_id for i in own}
        hospitals = {i.hospital_id for i in own}
        return LivePicture(
            at=self.picture.at,
            surge=self.picture.surge,
            incidents=[i.model_copy(update={"maybe_duplicate_of": None}) for i in own],
            units=[u for u in self.picture.units if u.id in units],
            hospitals=[h for h in self.picture.hospitals if h.id in hospitals],
            alerts=[],
        )


async def take(session: AsyncSession, fixes: Mapping[int, Fix], etas: Mapping[int, float]) -> City:
    # One moment for all four queries, so a unit cannot appear on two trips.
    await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    now = datetime.now(UTC)
    trips = (
        await session.execute(
            select(
                *INCIDENT,
                Assignment.ambulance_id,
                BedHold.hospital_id,
                DuplicateSuggestion.other_id,
            )
            .outerjoin(
                Assignment,
                (Assignment.incident_id == Incident.id) & Assignment.status.in_(ACTIVE),
            )
            .outerjoin(
                BedHold,
                (BedHold.incident_id == Incident.id) & (BedHold.status == HoldStatus.HELD),
            )
            .outerjoin(
                DuplicateSuggestion,
                (DuplicateSuggestion.incident_id == Incident.id)
                & DuplicateSuggestion.dismissed_at.is_(None),
            )
            .where(Incident.status.not_in(FINISHED))
            .order_by(Incident.severity, Incident.id)
        )
    ).all()
    units = (
        await session.execute(
            select(*UNIT).where(
                Ambulance.status != UnitStatus.OFFLINE, Ambulance.latitude.is_not(None)
            )
        )
    ).all()
    hospitals = (await session.scalars(select(Hospital))).all()
    alerts = await session.scalars(
        select(Alert).where(Alert.resolved_at.is_(None)).order_by(Alert.id)
    )

    names = {unit.id: unit.registration for unit in units}
    places = {hospital.id: hospital.name for hospital in hospitals}
    on_trip = {unit_id: incident.id for incident in trips if (unit_id := incident.ambulance_id)}

    still_open = {incident.id for incident in trips}

    def show_unit(unit: Any) -> LiveUnit:
        assert unit.latitude is not None and unit.longitude is not None and unit.last_seen_at  # noqa: S101
        fix = fixes.get(unit.id)
        if fix is None or fix.at < unit.last_seen_at:
            fix = Fix(unit.latitude, unit.longitude, unit.last_seen_at)
        return LiveUnit(
            id=unit.id,
            registration=unit.registration,
            equipment=Equipment(unit.equipment),
            status=UnitStatus(unit.status),
            latitude=fix.latitude,
            longitude=fix.longitude,
            seen_seconds_ago=max(0, int((now - fix.at).total_seconds())),
            incident_id=on_trip.get(unit.id),
        )

    picture = LivePicture(
        at=now,
        surge=await surge_is_on(session),
        units=[show_unit(unit) for unit in units],
        incidents=[
            LiveIncident(
                id=incident.id,
                severity=incident.severity,
                kind=Kind(incident.kind),
                status=TripStatus(incident.status),
                latitude=incident.latitude,
                longitude=incident.longitude,
                waiting_since=incident.waiting_since,
                created_at=incident.created_at,
                patient_aboard=incident.patient_aboard,
                unit_id=incident.ambulance_id,
                unit=names.get(incident.ambulance_id),
                hospital_id=incident.hospital_id,
                hospital=places.get(incident.hospital_id),
                severity_source=Source(incident.severity_source),
                severity_sign=Sign(incident.severity_sign) if incident.severity_sign else None,
                diverted=incident.diverted,
                maybe_duplicate_of=incident.other_id if incident.other_id in still_open else None,
                eta_seconds=round(etas[incident.id]) if incident.id in etas else None,
            )
            for incident in trips
        ],
        hospitals=[
            LiveHospital(id=h.id, name=h.name, latitude=h.latitude, longitude=h.longitude)
            for h in hospitals
        ],
        alerts=[LiveAlert.model_validate(alert) for alert in alerts],
    )
    return City(picture, {incident.id: incident.caller_id for incident in trips})
