"""Simulated bus devices, run as their own process, separate from the API.

A real device would behave the same way: wait for a trip assignment on
``bus/{bus_id}/trip``, then publish GPS fixes to ``bus/{bus_id}/location``.

    python -m app.simulation.device --bus-id bus-1 --bus-id bus-2
"""
import argparse
import asyncio
import json
import logging
import re
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from app.config import Settings
from app.domain.buses import BUS_ID_PATTERN, DEFAULT_BUS_ID, trip_topic
from app.simulation.route import MOCK_ROUTE, STEPS_PER_SEGMENT, interpolate_route
from app.simulation.simulator import simulate_trip

logger = logging.getLogger(__name__)


def parse_trip_assignment(payload: bytes | bytearray) -> str | None:
    try:
        trip_id = json.loads(payload.decode("utf-8"))["trip_id"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        return None
    return trip_id if isinstance(trip_id, str) and trip_id.strip() else None


class BusFleet:
    """Drives one simulated trip at a time per bus; a new assignment replaces the old one."""

    def __init__(self, bus_ids: list[str], host: str, port: int, interval_seconds: float) -> None:
        self.bus_ids = bus_ids
        self.host, self.port = host, port
        self.interval_seconds = interval_seconds
        self.route = interpolate_route(MOCK_ROUTE, STEPS_PER_SEGMENT)
        self._assignments: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._running: dict[str, asyncio.Task[None]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.client = mqtt.Client(CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def _on_connect(
        self, client: mqtt.Client, userdata: Any, flags: mqtt.ConnectFlags,
        reason_code: ReasonCode, properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        # Subscribing on every (re)connect keeps assignments flowing after a broker restart.
        for bus_id in self.bus_ids:
            client.subscribe(trip_topic(bus_id), qos=1)
        logger.info("Connected; waiting for trips for %s", ", ".join(self.bus_ids))

    def _on_message(self, client: mqtt.Client, userdata: Any, message: mqtt.MQTTMessage) -> None:
        trip_id = parse_trip_assignment(message.payload)
        bus_id = message.topic.split("/")[1]
        if trip_id is None or self._loop is None:
            logger.warning("Ignoring invalid trip assignment on %s", message.topic)
            return
        # Paho calls back on its own thread; hand over to the event loop.
        self._loop.call_soon_threadsafe(self._assignments.put_nowait, (bus_id, trip_id))

    def _publish(self, topic: str, payload: str) -> None:
        self.client.publish(topic, payload)

    async def _drive(self, bus_id: str, trip_id: str) -> None:
        logger.info("%s starting trip %s", bus_id, trip_id)
        try:
            await simulate_trip(
                self._publish, self.route, self.interval_seconds, trip_id=trip_id, bus_id=bus_id
            )
            logger.info("%s finished trip %s", bus_id, trip_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("%s failed while driving trip %s", bus_id, trip_id)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.client.connect_async(self.host, self.port)
        self.client.loop_start()
        try:
            while True:
                bus_id, trip_id = await self._assignments.get()
                previous = self._running.get(bus_id)
                if previous is not None and not previous.done():
                    logger.warning("%s reassigned; abandoning the previous trip", bus_id)
                    previous.cancel()
                self._running[bus_id] = asyncio.create_task(self._drive(bus_id, trip_id))
        finally:
            for task in self._running.values():
                task.cancel()
            await asyncio.gather(*self._running.values(), return_exceptions=True)
            self.client.disconnect()
            self.client.loop_stop()


def _bus_id(value: str) -> str:
    if not re.fullmatch(BUS_ID_PATTERN, value):
        raise argparse.ArgumentTypeError(f"invalid bus id: {value!r}")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated school bus devices")
    parser.add_argument("--bus-id", dest="bus_ids", action="append", type=_bus_id,
                        help=f"bus to simulate; repeatable (default: {DEFAULT_BUS_ID})")
    args = parser.parse_args()
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    fleet = BusFleet(
        args.bus_ids or [DEFAULT_BUS_ID], settings.mqtt_host, settings.mqtt_port,
        settings.simulation_interval_seconds,
    )
    try:
        asyncio.run(fleet.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
