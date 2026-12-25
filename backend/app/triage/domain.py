"""A second opinion on how serious a call is. Fixed rules for a simulation, not medical guidance.

The caller's answers decide first. A second opinion may only raise the severity, because sending
help too fast costs less than sending it too slowly.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.incidents.domain import Severity


class Source(StrEnum):
    ANSWERS = "answers"
    WORDS = "words"
    MODEL = "model"
    DISPATCHER = "dispatcher"


class Sign(StrEnum):
    """The only reasons a second opinion can give. A fixed list, so that text written by a
    caller can never appear on a screen as if the system had said it."""

    NOT_RESPONDING = "not_responding"
    NOT_BREATHING = "not_breathing"
    CHOKING = "choking"
    SEVERE_BLEEDING = "severe_bleeding"
    SEIZURE = "seizure"
    CHEST_PAIN = "chest_pain"
    STROKE = "stroke"
    HEAD_INJURY = "head_injury"
    SERIOUS_INJURY = "serious_injury"
    POISONING = "poisoning"
    PREGNANCY = "pregnancy"
    SICK_BABY = "sick_baby"
    BREATHLESS = "breathless"
    OTHER = "other"
    NONE = "none"


@dataclass(frozen=True)
class Opinion:
    severity: Severity
    sign: Sign


def raised(current: Severity, opinion: Opinion | None) -> Severity:
    """The more serious of the two. Never less serious than `current`."""
    return current if opinion is None else min(current, opinion.severity)
