"""Finds cases that need a person, and closes each alert once its cause is gone."""

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.outbox import emit
from app.events.schema import EventType
from app.incidents.models import Incident


class AlertKind(StrEnum):
    P1_NOT_ACCEPTED = "p1_not_accepted"
    NO_UNIT = "no_unit"
    SIGNAL_LOST = "signal_lost"
    BREAKDOWN = "breakdown"


# Each condition lists the incidents that need an alert of that kind right now.
CONDITIONS = {
    AlertKind.P1_NOT_ACCEPTED: """
        SELECT id FROM incidents
        WHERE status IN ('requested', 'offered') AND severity = 1
          AND waiting_since < now() - make_interval(secs => :p1_seconds)""",
    AlertKind.NO_UNIT: """
        SELECT id FROM incidents
        WHERE status = 'requested'
          AND waiting_since < now() - make_interval(secs => :no_unit_seconds)""",
    AlertKind.SIGNAL_LOST: """
        SELECT incident_id FROM assignments JOIN ambulances ON ambulances.id = ambulance_id
        WHERE assignments.status = 'accepted'
          AND last_seen_at < now() - make_interval(secs => :signal_seconds)""",
}
# A breakdown is reported by the driver, and is over once another unit accepts.
STILL_BROKEN_DOWN = "SELECT id FROM incidents WHERE status IN ('requested', 'offered')"


async def update_alerts(session: AsyncSession, settings: Settings) -> None:
    limits = {
        AlertKind.P1_NOT_ACCEPTED: {"p1_seconds": settings.alert_p1_seconds},
        AlertKind.NO_UNIT: {"no_unit_seconds": settings.alert_no_unit_seconds},
        AlertKind.SIGNAL_LOST: {"signal_seconds": settings.alert_signal_seconds},
    }
    for kind, condition in CONDITIONS.items():
        new = await session.execute(
            text(f"""
                INSERT INTO alerts (incident_id, kind)
                SELECT needed.*, '{kind.value}' FROM ({condition}) needed
                ON CONFLICT (incident_id, kind) WHERE resolved_at IS NULL DO NOTHING
                RETURNING incident_id"""),  # noqa: S608
            limits[kind],
        )
        for (incident_id,) in new.all():
            incident = await session.get_one(Incident, incident_id)
            emit(session, incident, EventType.INCIDENT_ESCALATED, reason=kind.value)
    for kind, condition in (*CONDITIONS.items(), (AlertKind.BREAKDOWN, STILL_BROKEN_DOWN)):
        await session.execute(
            text(f"""
                UPDATE alerts SET resolved_at = now()
                WHERE resolved_at IS NULL AND kind = '{kind.value}'
                  AND incident_id NOT IN ({condition})"""),  # noqa: S608
            limits.get(kind, {}),
        )


async def report_breakdown(session: AsyncSession, incident: Incident) -> None:
    emit(session, incident, EventType.INCIDENT_ESCALATED, reason=AlertKind.BREAKDOWN.value)
    await session.execute(
        text("""
            INSERT INTO alerts (incident_id, kind) VALUES (:id, 'breakdown')
            ON CONFLICT (incident_id, kind) WHERE resolved_at IS NULL DO NOTHING"""),
        {"id": incident.id},
    )


async def acknowledge(session: AsyncSession, alert_id: int) -> bool:
    found = await session.scalar(
        text("""
            UPDATE alerts SET acknowledged_at = coalesce(acknowledged_at, :now)
            WHERE id = :id AND resolved_at IS NULL RETURNING id"""),
        {"id": alert_id, "now": datetime.now(UTC)},
    )
    return found is not None
