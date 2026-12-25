from enum import StrEnum


class Role(StrEnum):
    CALLER = "caller"
    DRIVER = "driver"
    HOSPITAL = "hospital"
    DISPATCHER = "dispatcher"
    ADMIN = "admin"
