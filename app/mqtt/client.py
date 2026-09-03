import asyncio
import json
import logging
import threading
from typing import Any

import paho.mqtt.client as mqtt

from app.core.config import MQTT_TOPIC
from app.entities.models import Location


logger = logging.getLogger(__name__)


class MQTTService:
    def __init__(self, host: str = "localhost", port: int = 1883) -> None:
        self.host = host
        self.port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._location_queue: asyncio.Queue[Location] | None = None
        self.connected = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    @property
    def is_connected(self) -> bool:
        return self.connected.is_set()

    def start(
        self,
        loop: asyncio.AbstractEventLoop,
        location_queue: asyncio.Queue[Location],
    ) -> None:
        self._loop = loop
        self._location_queue = location_queue
        self.client.connect(self.host, self.port)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()
        self.connected.clear()

    def publish(self, topic: str, payload: str) -> None:
        result = self.client.publish(topic, payload)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed with code {result.rc}")

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: mqtt.Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        client.subscribe(MQTT_TOPIC)
        self.connected.set()
        logger.info("Connected to MQTT and subscribed to %s", MQTT_TOPIC)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: mqtt.Properties | None,
    ) -> None:
        self.connected.clear()

    def _on_message(
        self, client: mqtt.Client, userdata: Any, message: mqtt.MQTTMessage
    ) -> None:
        try:
            raw = json.loads(message.payload.decode("utf-8"))
            location = {"lat": float(raw["lat"]), "lon": float(raw["lon"])}
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            logger.warning("Ignoring invalid MQTT location payload")
            return

        if self._loop is not None and self._location_queue is not None:
            # Paho invokes callbacks on its network thread, so schedule the queue
            # operation on FastAPI's event-loop thread instead of touching it here.
            self._loop.call_soon_threadsafe(self._location_queue.put_nowait, location)
