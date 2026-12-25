"""Loads every table, so any process that saves data knows about all the links between them.

Import this in each program that runs on its own. Without it, saving a row that refers to a
table nobody imported fails.
"""

from app.audit.models import AuditEntry
from app.dispatch.models import Alert, Assignment, BedHold, DispatchDecision
from app.fleet.models import Ambulance
from app.hospitals.models import BedInventory, Hospital
from app.identity.models import RefreshToken, User
from app.incidents.models import Incident

__all__ = [
    "Alert",
    "Ambulance",
    "Assignment",
    "AuditEntry",
    "BedHold",
    "BedInventory",
    "DispatchDecision",
    "Hospital",
    "Incident",
    "RefreshToken",
    "User",
]
