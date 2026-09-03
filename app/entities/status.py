from enum import Enum


class StudentStatus(str, Enum):
    WAITING = "WAITING"
    ON_BUS = "ON_BUS"
    DROPPED_OFF = "DROPPED_OFF"


class TripStatus(str, Enum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
