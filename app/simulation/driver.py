"""Keeps a public demo alive: starts a trip on each bus whenever it is idle.

``python -m app.simulation.driver --base-url http://api:8000 --bus-id bus-1 --bus-id bus-2``

It is an ordinary API client (admin token, plain HTTP), separate from the API and from the
simulated devices. After a trip ends it waits ``--pause`` seconds, so a visitor sees the whole
cycle: waiting, on the bus, dropped off, and then the next trip beginning.
"""
import argparse
import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.domain.buses import DEFAULT_BUS_ID

logger = logging.getLogger(__name__)


@dataclass
class BusSlot:
    bus_id: str
    trip_id: str | None = None
    idle_since: float | None = None  # when the last trip was seen ending


def next_action(trip_status: str | None, idle_since: float | None, now: float, pause: float) -> str:
    """``"start"`` when the bus has never driven, or its last trip ended ``pause`` seconds ago."""
    if trip_status == "IN_PROGRESS":
        return "wait"
    if idle_since is None:
        return "start" if trip_status is None else "wait"  # an ended trip is timed from now on
    return "start" if now - idle_since >= pause else "wait"


class Driver:
    def __init__(self, base_url: str, admin_token: str, bus_ids: list[str], pause: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-Admin-Token": admin_token, "Content-Type": "application/json"}
        self.slots = [BusSlot(bus_id) for bus_id in bus_ids]
        self.pause = pause

    def _request(
        self, method: str, path: str, body: dict[str, str] | None = None
    ) -> tuple[int, dict[str, Any]]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=self.headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, {}

    def _trip_status(self, slot: BusSlot) -> str | None:
        if slot.trip_id is None:
            return None
        status, trip = self._request("GET", f"/trips/{slot.trip_id}")
        return trip.get("status") if status == 200 else "UNKNOWN"

    def tick(self, now: float) -> None:
        for slot in self.slots:
            trip_status = self._trip_status(slot)
            if trip_status not in (None, "IN_PROGRESS") and slot.idle_since is None:
                slot.idle_since = now
            if next_action(trip_status, slot.idle_since, now, self.pause) != "start":
                continue
            status, trip = self._request("POST", "/trips", {"bus_id": slot.bus_id})
            if status == 201:
                slot.trip_id, slot.idle_since = trip["id"], None
                logger.info("Started trip %s on %s", slot.trip_id, slot.bus_id)
            else:
                logger.warning("Could not start a trip on %s: HTTP %s", slot.bus_id, status)

    def run(self, poll_seconds: float) -> None:
        while True:
            try:
                self.tick(time.monotonic())
            except (urllib.error.URLError, OSError):
                logger.warning("API unreachable; retrying")
            time.sleep(poll_seconds)


def main() -> None:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Starts demo trips whenever a bus is idle")
    parser.add_argument("--base-url", default=str(settings.e2e_base_url))
    parser.add_argument("--bus-id", dest="bus_ids", action="append")
    parser.add_argument("--pause", type=float, default=60.0, help="seconds between trips")
    parser.add_argument("--poll", type=float, default=2.0, help="seconds between checks")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    driver = Driver(args.base_url, settings.admin_token, args.bus_ids or [DEFAULT_BUS_ID], args.pause)
    try:
        driver.run(args.poll)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
