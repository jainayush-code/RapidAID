"""Who is told what. Plain functions: no database and no Kafka."""

from dataclasses import dataclass

from app.events.schema import Event, EventType
from app.hospitals.domain import BedType
from app.incidents.domain import Kind, TripStatus

BED = {BedType.GENERAL: "general", BedType.TRAUMA: "trauma", BedType.ICU: "ICU"}
KIND = {
    Kind.ACCIDENT: "road accident",
    Kind.CHEST_PAIN: "chest pain",
    Kind.INJURY: "injury",
    Kind.ILLNESS: "sudden illness",
    Kind.TRANSFER: "planned transfer",
}


@dataclass(frozen=True)
class Messages:
    caller: str | None = None
    hospital: str | None = None


def messages_for(event: Event) -> Messages:
    data = event.payload
    bed = BED[data.bed_type]
    match event.type:
        case EventType.ASSIGNMENT_ACCEPTED:
            return Messages(caller=f"Ambulance {data.unit} is on the way.")
        case EventType.TRIP_REASSIGNED if data.reason == "diverted":
            return Messages(
                caller="Your ambulance was called to someone in mortal danger nearby. "
                "You keep your place, and another one is being sent."
            )
        case EventType.TRIP_REASSIGNED:
            return Messages(caller="Your ambulance had a problem. Another one is being sent.")
        case EventType.TRIP_ADVANCED if data.trip_status == TripStatus.AT_PICKUP:
            return Messages(caller="The ambulance has arrived.")
        case EventType.TRIP_ADVANCED if data.trip_status == TripStatus.TO_HOSPITAL:
            return Messages(
                caller="On the way to hospital.",
                hospital=f"The patient for the {bed} bed has left and is coming now.",
            )
        case EventType.BED_HELD:
            return Messages(
                hospital=f"P{data.severity} patient, {KIND[data.kind]}. "
                f"{bed[0].upper()}{bed[1:]} bed held."
            )
        case EventType.BED_RELEASED:
            return Messages(hospital=f"The patient for the {bed} bed is no longer coming.")
        case EventType.INCIDENT_COMPLETED:
            return Messages(
                caller="Arrived at hospital.", hospital=f"The {bed} patient has been handed over."
            )
        case EventType.INCIDENT_CANCELLED if data.reason == "duplicate":
            return Messages(
                caller="This was reported before, and help is on the way for that call. "
                "If yours is a different emergency, say so in the app."
            )
        case EventType.INCIDENT_ESCALATED if data.reason == "reopened":
            return Messages(caller="Your request is open again. An ambulance is being found.")
        case EventType.INCIDENT_CANCELLED:
            return Messages(caller="Your request was cancelled.")
        case _:
            return Messages()
