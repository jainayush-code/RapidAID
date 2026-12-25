from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text

from app.core.db import Db
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import allow

router = APIRouter(prefix="/analytics", tags=["analytics"])
Reader = Annotated[User, Depends(allow(Role.DISPATCHER, Role.ADMIN))]


class Spread(BaseModel):
    """Seconds since the SOS. Null until there is something to measure."""

    median: float | None
    p90: float | None


class SeverityTimes(BaseModel):
    severity: int
    incidents: int
    first_offer: Spread
    accepted: Spread
    arrived: Spread


class ResponseTimes(BaseModel):
    hours: int
    severities: list[SeverityTimes]
    offers: dict[str, int]


TIMES = text("""
    WITH trips AS (
        SELECT incident_id, min(severity) AS severity,
               min(occurred_at) FILTER (WHERE type = 'incident.requested') AS requested,
               min(occurred_at) FILTER (WHERE type = 'offer.created') AS offered,
               min(occurred_at) FILTER (WHERE type = 'assignment.accepted') AS accepted,
               min(occurred_at) FILTER (WHERE type = 'trip.advanced'
                                        AND trip_status = 'at_pickup') AS arrived
        FROM trip_events
        WHERE incident_id IN (
            SELECT incident_id FROM trip_events
            WHERE type = 'incident.requested'
              AND occurred_at >= now() - make_interval(hours => :hours)
        )
        GROUP BY incident_id
    ), waits AS (
        SELECT severity,
               extract(epoch FROM offered - requested)::float8 AS offered,
               extract(epoch FROM accepted - requested)::float8 AS accepted,
               extract(epoch FROM arrived - requested)::float8 AS arrived
        FROM trips
    )
    SELECT severity, count(*),
           percentile_cont(ARRAY[0.5, 0.9]) WITHIN GROUP (ORDER BY offered),
           percentile_cont(ARRAY[0.5, 0.9]) WITHIN GROUP (ORDER BY accepted),
           percentile_cont(ARRAY[0.5, 0.9]) WITHIN GROUP (ORDER BY arrived)
    FROM waits GROUP BY severity ORDER BY severity
""")
OUTCOMES = text("""
    SELECT type, count(*) FROM trip_events
    WHERE type IN ('assignment.accepted', 'offer.rejected', 'offer.expired')
      AND occurred_at >= now() - make_interval(hours => :hours)
    GROUP BY type
""")


def spread(pair: list[float | None] | None) -> Spread:
    median, p90 = pair or (None, None)
    return Spread(median=median, p90=p90)


@router.get("/response-times")
async def response_times(
    _: Reader, session: Db, hours: Annotated[int, Query(ge=1, le=24 * 90)] = 24
) -> ResponseTimes:
    """From the copy built from events, so heavy reports never slow a booking."""
    times = await session.execute(TIMES, {"hours": hours})
    outcomes = await session.execute(OUTCOMES, {"hours": hours})
    counted = {kind: count for kind, count in outcomes}
    return ResponseTimes(
        hours=hours,
        severities=[
            SeverityTimes(
                severity=severity,
                incidents=incidents,
                first_offer=spread(offered),
                accepted=spread(accepted),
                arrived=spread(arrived),
            )
            for severity, incidents, offered, accepted, arrived in times
        ],
        offers={
            "accepted": counted.get("assignment.accepted", 0),
            "rejected": counted.get("offer.rejected", 0),
            "expired": counted.get("offer.expired", 0),
        },
    )
