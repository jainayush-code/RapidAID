"""Finds reports that may be about the same patient. It only suggests: a person decides, because
linking two different patients by mistake would leave one of them without help."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.incidents.domain import Kind
from app.incidents.models import Incident
from app.triage.words import simplify

NEAR_METRES = 300.0
SOON_SECONDS = 15 * 60.0
ENOUGH = 0.6
RELATED = {frozenset((Kind.ACCIDENT, Kind.INJURY)): 0.8}


class DuplicateSuggestion(Base):
    __tablename__ = "duplicate_suggestions"
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), primary_key=True)
    other_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    score: Mapped[float]
    metres: Mapped[int]
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class Report:
    kind: Kind
    note: str | None


def alike(one: str, other: str) -> float:
    """0 to 1: how many groups of three letters two texts share. Works in any script, and
    forgives spelling, but does not recognise a translation."""

    def groups(value: str) -> set[str]:
        padded = f"  {simplify(value)} "
        return {padded[i : i + 3] for i in range(len(padded) - 2)}

    a, b = groups(one), groups(other)
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def likeness(new: Report, old: Report, metres: float, seconds: float) -> float:
    """0 to 1. With two notes, near and soon alone are not enough: in a crash with many hurt,
    every patient is near and soon."""
    if metres > NEAR_METRES or seconds > SOON_SECONDS:
        return 0.0
    kinds = 1.0 if new.kind == old.kind else RELATED.get(frozenset((new.kind, old.kind)), 0.0)
    near, soon = 1 - metres / NEAR_METRES, 1 - seconds / SOON_SECONDS
    if new.note and old.note:
        return kinds * (0.3 * near + 0.2 * soon + 0.5 * min(1.0, 1.5 * alike(new.note, old.note)))
    return kinds * (0.6 * near + 0.4 * soon)


NEARBY = text("""
    SELECT other.id, ST_Distance(other.location, new.location) AS metres,
           extract(epoch FROM new.created_at - other.created_at)::float8 AS seconds
    FROM incidents new JOIN incidents other
      ON other.id < new.id AND other.status NOT IN ('completed', 'cancelled')
     AND ST_DWithin(other.location, new.location, :metres)
     AND other.created_at > new.created_at - make_interval(secs => :seconds)
    WHERE new.id = :id
    ORDER BY metres LIMIT 5
""")


async def suggest(session: AsyncSession, incident_id: int, notes_kept: bool) -> bool:
    """Look once at a new incident. The caller commits."""
    new = await session.get(Incident, incident_id)
    if new is None or new.duplicates_checked:
        return False
    new.duplicates_checked = True
    values = {"id": incident_id, "metres": NEAR_METRES, "seconds": SOON_SECONDS}
    best: tuple[float, int, float] | None = None
    for other_id, metres, seconds in (await session.execute(NEARBY, values)).all():
        other = await session.get_one(Incident, other_id)
        found = likeness(
            Report(Kind(new.kind), new.note if notes_kept else None),
            Report(Kind(other.kind), other.note if notes_kept else None),
            metres,
            seconds,
        )
        if found >= ENOUGH and (best is None or found > best[0]):
            best = found, other_id, metres
    if best is None:
        return False
    session.add(
        DuplicateSuggestion(
            incident_id=incident_id, other_id=best[1], score=best[0], metres=round(best[2])
        )
    )
    return True


async def unchecked(session: AsyncSession, limit: int) -> list[int]:
    rows = await session.scalars(
        select(Incident.id)
        .where(Incident.duplicates_checked.is_(False))
        .order_by(Incident.id)
        .limit(limit)
    )
    return list(rows)
