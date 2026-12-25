from enum import StrEnum


class Equipment(StrEnum):
    BASIC = "basic"
    ADVANCED = "advanced"


class UnitStatus(StrEnum):
    OFFLINE = "offline"
    AVAILABLE = "available"
    BUSY = "busy"
