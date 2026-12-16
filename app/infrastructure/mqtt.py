import asyncio
import json
import logging
import threading
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from app.domain.buses import (
    LOCATION_SUBSCRIPTION,
    bus_id_from_location_topic,
    is_valid_coordinate,
    trip_assignment_payload,
    trip_topic,
)
from app.domain.models import Location, Telemetry

logger = logging.getLogger(__name__)


class MQTTService:
    def __init__(
        self, host: str = "localhost", port: int = 1883,
        username: str | None = None, password: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._location_queue: asyncio.Queue[Telemetry] | None = None
        self.connected = threading.Event()
        self.client = mqtt.Client(CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        if username is not None:
            self.client.username_pw_set(username, password)

    @property
    def is_connected(self) -> bool:
        return self.connected.is_set()

    def start(
        self,
        loop: asyncio.AbstractEventLoop,
        location_queue: asyncio.Queue[Telemetry],
    ) -> None:
        self._loop = loop
        self._location_queue = location_queue
        self.client.connect(self.host, self.port)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()
        self.connected.clear()

    def dispatch_trip(self, bus_id: str, trip_id: str, stops: tuple[Location, ...]) -> None:
        # QoS 1: the assignment must reach the broker even across a brief reconnect.
        result = self.client.publish(trip_topic(bus_id), trip_assignment_payload(trip_id, stops), qos=1)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed with code {result.rc}")

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        client.subscribe(LOCATION_SUBSCRIPTION)
        self.connected.set()
        logger.info("Connected to MQTT and subscribed to %s", LOCATION_SUBSCRIPTION)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        self.connected.clear()

    def _on_message(
        self, client: mqtt.Client, userdata: Any, message: mqtt.MQTTMessage
    ) -> None:
        try:
            bus_id = bus_id_from_location_topic(message.topic)
            if bus_id is None:
                raise ValueError("Unexpected topic")
            raw = json.loads(message.payload.decode("utf-8"))
            trip_id = raw["trip_id"]
            sequence = raw["sequence"]
            if type(sequence) is not int or sequence < 0:
                raise ValueError("Sequence must be a non-negative integer")
            lat, lon = float(raw["lat"]), float(raw["lon"])
            if not isinstance(trip_id, str) or not trip_id.strip():
                raise ValueError("Missing trip identity")
            if not is_valid_coordinate(lat, lon):
                raise ValueError("Invalid coordinates")
            location: Telemetry = {
                "bus_id": bus_id, "trip_id": trip_id, "sequence": sequence, "lat": lat, "lon": lon,
            }
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            logger.warning("Ignoring invalid MQTT location payload")
            return

        if self._loop is not None and self._location_queue is not None:
            # Paho invokes callbacks on its network thread, so schedule the queue
            # operation on FastAPI's event-loop thread instead of touching it here.
            self._loop.call_soon_threadsafe(self._location_queue.put_nowait, location)
