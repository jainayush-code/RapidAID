"""Rules about severity and trips. Nothing here knows about the web or the database."""

from enum import IntEnum, StrEnum

from app.hospitals.domain import BedType


class Severity(IntEnum):
    P1 = 1
    P2 = 2
    P3 = 3
    P4 = 4


class Answer(StrEnum):
    YES = "yes"
    NO = "no"
    NOT_SURE = "not_sure"


class Kind(StrEnum):
    ACCIDENT = "accident"
    CHEST_PAIN = "chest_pain"
    INJURY = "injury"
    ILLNESS = "illness"
    TRANSFER = "transfer"


def triage(awake: Answer, breathing: Answer, bleeding: Answer, kind: Kind) -> Severity:
    """Fixed rules for a simulation, not medical guidance.

    "Not sure" counts as the worse answer: sending help too fast costs less than
    sending it too slowly.
    """
    if awake != Answer.YES or breathing != Answer.YES:
        return Severity.P1
    if bleeding != Answer.NO or kind in (Kind.ACCIDENT, Kind.CHEST_PAIN):
        return Severity.P2
    if kind == Kind.TRANSFER:
        return Severity.P4
    return Severity.P3


def bed_needed(severity: Severity, bleeding: Answer, kind: Kind) -> BedType:
    if kind in (Kind.ACCIDENT, Kind.INJURY) or bleeding == Answer.YES:
        return BedType.TRAUMA
    if severity == Severity.P1 or kind == Kind.CHEST_PAIN:
        return BedType.ICU
    return BedType.GENERAL


def specialty_needed(kind: Kind) -> str | None:
    """Preferred, not required: a free bed elsewhere beats no bed."""
    return {Kind.CHEST_PAIN: "cardiac", Kind.ACCIDENT: "trauma", Kind.INJURY: "trauma"}.get(kind)


class TripStatus(StrEnum):
    REQUESTED = "requested"
    OFFERED = "offered"
    ACCEPTED = "accepted"
    AT_PICKUP = "at_pickup"
    TO_HOSPITAL = "to_hospital"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TripEvent(StrEnum):
    OFFER = "offer"
    ACCEPT = "accept"
    REJECT = "reject"
    EXPIRE = "expire"
    ARRIVE = "arrive"
    DEPART = "depart"
    COMPLETE = "complete"
    BREAK_DOWN = "break_down"
    DIVERT = "divert"
    REASSIGN = "reassign"
    CANCEL = "cancel"
    REOPEN = "reopen"  # only a case that was closed as a duplicate


# Every allowed move. Anything missing is refused.
MOVES: dict[TripStatus, dict[TripEvent, TripStatus]] = {
    TripStatus.REQUESTED: {
        TripEvent.OFFER: TripStatus.OFFERED,
        TripEvent.CANCEL: TripStatus.CANCELLED,
    },
    TripStatus.OFFERED: {
        TripEvent.ACCEPT: TripStatus.ACCEPTED,
        TripEvent.REJECT: TripStatus.REQUESTED,
        TripEvent.EXPIRE: TripStatus.REQUESTED,
        TripEvent.REASSIGN: TripStatus.REQUESTED,
        TripEvent.CANCEL: TripStatus.CANCELLED,
    },
    TripStatus.ACCEPTED: {
        TripEvent.ARRIVE: TripStatus.AT_PICKUP,
        TripEvent.BREAK_DOWN: TripStatus.REQUESTED,
        TripEvent.DIVERT: TripStatus.REQUESTED,
        TripEvent.REASSIGN: TripStatus.REQUESTED,
        TripEvent.CANCEL: TripStatus.CANCELLED,
    },
    TripStatus.AT_PICKUP: {
        TripEvent.DEPART: TripStatus.TO_HOSPITAL,
        TripEvent.BREAK_DOWN: TripStatus.REQUESTED,
        TripEvent.REASSIGN: TripStatus.REQUESTED,
        TripEvent.CANCEL: TripStatus.CANCELLED,
    },
    TripStatus.TO_HOSPITAL: {
        TripEvent.COMPLETE: TripStatus.COMPLETED,
        TripEvent.BREAK_DOWN: TripStatus.REQUESTED,
        TripEvent.REASSIGN: TripStatus.REQUESTED,
    },
    TripStatus.COMPLETED: {},
    TripStatus.CANCELLED: {TripEvent.REOPEN: TripStatus.REQUESTED},
}


class MoveNotAllowed(Exception):
    def __init__(self, status: TripStatus, event: TripEvent) -> None:
        super().__init__(
            f"Cannot {event.replace('_', ' ')} a trip that is {status.replace('_', ' ')}"
        )


def next_status(status: TripStatus, event: TripEvent) -> TripStatus:
    try:
        return MOVES[status][event]
    except KeyError:
        raise MoveNotAllowed(status, event) from None
