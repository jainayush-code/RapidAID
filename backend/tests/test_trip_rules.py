"""Severity and trip rules: plain functions, so no Docker is needed."""

from contextlib import suppress

import pytest

from app.hospitals.domain import BedType
from app.incidents.domain import (
    MOVES,
    Answer,
    Kind,
    MoveNotAllowed,
    Severity,
    TripEvent,
    TripStatus,
    bed_needed,
    next_status,
    triage,
)

YES, NO, NOT_SURE = Answer.YES, Answer.NO, Answer.NOT_SURE


@pytest.mark.parametrize(
    ("awake", "breathing", "bleeding", "kind", "severity", "bed"),
    [
        (NO, YES, NO, Kind.ILLNESS, Severity.P1, BedType.ICU),
        (YES, NO, NO, Kind.ACCIDENT, Severity.P1, BedType.TRAUMA),
        (YES, NOT_SURE, NO, Kind.ILLNESS, Severity.P1, BedType.ICU),
        (YES, YES, YES, Kind.INJURY, Severity.P2, BedType.TRAUMA),
        (YES, YES, NO, Kind.CHEST_PAIN, Severity.P2, BedType.ICU),
        (YES, YES, NO, Kind.INJURY, Severity.P3, BedType.TRAUMA),
        (YES, YES, NO, Kind.ILLNESS, Severity.P3, BedType.GENERAL),
        (YES, YES, NO, Kind.TRANSFER, Severity.P4, BedType.GENERAL),
        (NO, YES, NO, Kind.TRANSFER, Severity.P1, BedType.ICU),
    ],
)
def test_triage(
    awake: Answer, breathing: Answer, bleeding: Answer, kind: Kind, severity: Severity, bed: BedType
) -> None:
    assert triage(awake, breathing, bleeding, kind) == severity
    assert bed_needed(severity, bleeding, kind) == bed


def test_a_worse_answer_never_lowers_severity() -> None:
    for kind in Kind:
        best = triage(YES, YES, NO, kind)
        for awake in Answer:
            for breathing in Answer:
                for bleeding in Answer:
                    assert triage(awake, breathing, bleeding, kind) <= best


ALLOWED = {
    ("requested", "offer", "offered"),
    ("requested", "cancel", "cancelled"),
    ("offered", "accept", "accepted"),
    ("offered", "reject", "requested"),
    ("offered", "expire", "requested"),
    ("offered", "cancel", "cancelled"),
    ("offered", "reassign", "requested"),
    ("accepted", "reassign", "requested"),
    ("at_pickup", "reassign", "requested"),
    ("to_hospital", "reassign", "requested"),
    ("accepted", "arrive", "at_pickup"),
    ("accepted", "break_down", "requested"),
    ("accepted", "divert", "requested"),
    ("accepted", "cancel", "cancelled"),
    ("at_pickup", "depart", "to_hospital"),
    ("at_pickup", "break_down", "requested"),
    ("at_pickup", "cancel", "cancelled"),
    ("to_hospital", "complete", "completed"),
    ("to_hospital", "break_down", "requested"),
    ("cancelled", "reopen", "requested"),
}


def test_every_status_and_event_pair() -> None:
    """The table is repeated here on purpose: a change needs two deliberate edits."""
    assert set(MOVES) == set(TripStatus)
    accepted = set()
    for status in TripStatus:
        for event in TripEvent:
            with suppress(MoveNotAllowed):
                accepted.add((status.value, event.value, next_status(status, event).value))
    assert accepted == ALLOWED
