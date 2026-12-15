"""The bus <-> backend messaging contract (MQTT topics) and bus identity.

    bus/{bus_id}/location   device -> API   {"trip_id", "sequence", "lat", "lon"}
    bus/{bus_id}/trip       API -> device   {"trip_id"}  (the bus's trip assignment)
"""
DEFAULT_BUS_ID = "bus-1"
# Restricted so an ID can never inject MQTT topic separators or wildcards.
BUS_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
LOCATION_SUBSCRIPTION = "bus/+/location"


def location_topic(bus_id: str) -> str:
    return f"bus/{bus_id}/location"


def trip_topic(bus_id: str) -> str:
    return f"bus/{bus_id}/trip"


def _bus_id_from_topic(topic: str, leaf: str) -> str | None:
    parts = topic.split("/")
    if len(parts) == 3 and parts[0] == "bus" and parts[2] == leaf and parts[1]:
        return parts[1]
    return None


def bus_id_from_location_topic(topic: str) -> str | None:
    return _bus_id_from_topic(topic, "location")


def bus_id_from_trip_topic(topic: str) -> str | None:
    return _bus_id_from_topic(topic, "trip")
