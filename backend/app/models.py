"""Loads every table, so any process that saves data knows about all the links between them.

Import this in each program that runs on its own. Without it, saving a row that refers to a
table nobody imported fails.
"""

from app.analytics.models import AnalyticsOffset, TripEvent
from app.audit.models import AuditEntry
from app.dispatch.models import Alert, Assignment, BedHold, CityMode, DispatchDecision
from app.events.outbox import OutboxEvent
from app.fleet.models import Ambulance
from app.hospitals.models import BedInventory, Hospital
from app.identity.models import RefreshToken, User
from app.incidents.duplicates import DuplicateSuggestion
from app.incidents.models import Incident
from app.notifications.models import Notification

__all__ = [
    "Alert",
    "Ambulance",
    "AnalyticsOffset",
    "Assignment",
    "AuditEntry",
    "BedHold",
    "BedInventory",
    "CityMode",
    "DispatchDecision",
    "DuplicateSuggestion",
    "Hospital",
    "Incident",
    "Notification",
    "OutboxEvent",
    "RefreshToken",
    "TripEvent",
    "User",
]
