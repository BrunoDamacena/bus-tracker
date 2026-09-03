import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol
from uuid import uuid4

from app.entities.models import Telemetry, StudentDefinition, StudentState, TripState
from app.entities.status import StudentStatus, TripStatus
from app.entities.events import StudentEvent, location_event, status_event, trip_status_event
from app.mocks.route import MOCK_ROUTE, STEPS_PER_SEGMENT, interpolate_route, simulate_trip
from app.mocks.students import STUDENT_DEFINITIONS

logger = logging.getLogger(__name__)


class TripInProgress(Exception):
    pass


class BrokerUnavailable(Exception):
    pass


class TripNotFound(Exception):
    pass


class StudentNotFound(Exception):
    pass


class TelemetryPublisher(Protocol):
    @property
    def is_connected(self) -> bool: ...

    def publish(self, topic: str, payload: str) -> None: ...


class StudentEventBroadcaster(Protocol):
    async def broadcast(self, key: tuple[str, str], event: StudentEvent) -> None: ...


def build_trip(trip_id: str, definitions: tuple[StudentDefinition, ...]) -> TripState:
    return {
        "id": trip_id,
        "status": TripStatus.IN_PROGRESS,
        "failure_reason": None,
        "current_location": None,
        "students": {
            student["id"]: {
                "id": student["id"],
                "name": student["name"],
                "status": StudentStatus.WAITING,
                "pickup_route_index": student["pickup_route_index"],
                "dropoff_route_index": student["dropoff_route_index"],
            }
            for student in definitions
        },
    }


class TripController:
    def __init__(
        self,
        mqtt_service: TelemetryPublisher,
        websocket_manager: StudentEventBroadcaster,
        interval_seconds: float = 1.0,
        telemetry_timeout_seconds: float = 10.0,
    ) -> None:
        self.mqtt = mqtt_service
        self.websockets = websocket_manager
        self.interval_seconds = interval_seconds
        self.telemetry_timeout_seconds = telemetry_timeout_seconds
        self.route = interpolate_route(MOCK_ROUTE, STEPS_PER_SEGMENT)
        self.trips: dict[str, TripState] = {}
        self.trip_definitions: dict[str, tuple[StudentDefinition, ...]] = {}
        self.active_trip_id: str | None = None
        self.location_queue: asyncio.Queue[Telemetry] = asyncio.Queue()
        self.simulation_task: asyncio.Task[None] | None = None
        self.timeout_task: asyncio.Task[None] | None = None
        self._last_progress = 0.0
        self._expected_location_index = 0
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def _track_task(self, task: asyncio.Task[None]) -> asyncio.Task[None]:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def start(
        self, definitions: tuple[StudentDefinition, ...] = STUDENT_DEFINITIONS
    ) -> TripState:
        async with self._lock:
            if self.active_trip_id is not None:
                raise TripInProgress("A trip is already in progress")
            if not self.mqtt.is_connected:
                raise BrokerUnavailable("MQTT broker is not connected")

            trip_id = str(uuid4())
            self.trips[trip_id] = build_trip(trip_id, definitions)
            self.trip_definitions[trip_id] = definitions
            self.active_trip_id = trip_id
            self._expected_location_index = 0
            self._drain_location_queue()
            self._last_progress = asyncio.get_running_loop().time()
            self.simulation_task = self._track_task(asyncio.create_task(
                self._run_simulation(trip_id)
            ))
            self.timeout_task = self._track_task(asyncio.create_task(self._watch_telemetry(trip_id)))
            return self.snapshot(trip_id)

    async def stop(self) -> None:
        async with self._lock:
            tasks = list(self._tasks)
            self.simulation_task = None
            self.timeout_task = None
            for task in tasks:
                task.cancel()
        # Never await a task under the lock: its failure cleanup may need it.
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_simulation(self, trip_id: str) -> None:
        try:
            await simulate_trip(
                self.mqtt.publish, self.route, self.interval_seconds, trip_id=trip_id
            )
        except Exception:
            logger.exception("Simulation failed for trip %s", trip_id)
            await self._fail_trip(trip_id, "PUBLISH_FAILED")

    async def _watch_telemetry(self, trip_id: str) -> None:
        while self.active_trip_id == trip_id:
            remaining = (self._last_progress + self.telemetry_timeout_seconds
                         - asyncio.get_running_loop().time())
            if remaining > 0:
                await asyncio.sleep(remaining)
            else:
                await self._fail_trip(trip_id, "TELEMETRY_TIMEOUT", check_timeout=True)
                return

    async def _fail_trip(
        self, trip_id: str, reason: str, *, check_timeout: bool = False
    ) -> None:
        async with self._lock:
            if self.active_trip_id != trip_id:
                return
            if check_timeout and (
                asyncio.get_running_loop().time() - self._last_progress
                < self.telemetry_timeout_seconds
            ):
                # Progress may have arrived while waiting for the state lock.
                self.timeout_task = self._track_task(asyncio.create_task(self._watch_telemetry(trip_id)))
                return
            trip = self.trips[trip_id]
            trip["status"] = TripStatus.FAILED
            trip["failure_reason"] = reason
            tasks = [task for task in (self.simulation_task, self.timeout_task)
                     if task is not None and task is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            self.active_trip_id = None
            event = trip_status_event(trip_id, TripStatus.FAILED, reason)
            student_ids = list(trip["students"])
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.warning("Trip %s failed: %s", trip_id, reason)
        # Failure notification must not keep the bus occupied. Slow-client
        # isolation for ordinary broadcasts is a separate follow-up.
        for student_id in student_ids:
            try:
                await asyncio.wait_for(
                    self.websockets.broadcast((trip_id, student_id), event), timeout=1
                )
            except Exception:
                logger.warning("Could not notify student %s of trip failure", student_id)

    def snapshot(self, trip_id: str) -> TripState:
        trip = self._get_trip(trip_id)
        location = trip["current_location"]
        return {
            "id": trip["id"],
            "status": trip["status"],
            "failure_reason": trip["failure_reason"],
            "current_location": location.copy() if location else None,
            "students": {
                student_id: student.copy()
                for student_id, student in trip["students"].items()
            },
        }

    def student_snapshot(self, trip_id: str, student_id: str) -> StudentState:
        student = self._get_trip(trip_id)["students"].get(student_id)
        if student is None:
            raise StudentNotFound("Student not found")
        return student.copy()

    @asynccontextmanager
    async def student_subscription(
        self, trip_id: str, student_id: str
    ) -> AsyncIterator[StudentState]:
        # Serialize the initial status and connection registration with telemetry
        # transitions so a new client cannot miss boarding or see stale status.
        async with self._lock:
            yield self.student_snapshot(trip_id, student_id)

    def parent_is_authorized(
        self, trip_id: str, student_id: str, parent_token: str
    ) -> bool:
        definition = next(
            (
                student
                for student in self.trip_definitions.get(trip_id, ())
                if student["id"] == student_id
            ),
            None,
        )
        return definition is not None and secrets.compare_digest(
            definition["parent_token"], parent_token
        )

    async def consume_locations(self) -> None:
        while True:
            location = await self.location_queue.get()
            try:
                await self._process_location(location)
            except Exception:
                logger.exception("Telemetry processing failed for trip %s", location["trip_id"])
                await self._fail_trip(location["trip_id"], "TELEMETRY_PROCESSING_FAILED")
            finally:
                self.location_queue.task_done()

    async def _process_location(self, telemetry: Telemetry) -> None:
        async with self._lock:
            if self.active_trip_id is None or telemetry["trip_id"] != self.active_trip_id:
                return

            location = {"lat": telemetry["lat"], "lon": telemetry["lon"]}
            route_index = telemetry["sequence"]
            if (type(route_index) is not int
                    or not self._expected_location_index <= route_index < len(self.route)):
                return

            trip_id = self.active_trip_id
            if route_index > self._expected_location_index:
                logger.warning("Trip %s skipped telemetry sequences %s through %s",
                               trip_id, self._expected_location_index, route_index - 1)
            trip = self.trips[trip_id]
            trip["current_location"] = location
            self._last_progress = asyncio.get_running_loop().time()

            for student in trip["students"].values():
                # Sequence is the mock route index. Crossing a stop applies its
                # transition, but missing GPS positions are never synthesized.
                if (student["status"] == StudentStatus.WAITING
                        and route_index >= student["pickup_route_index"]):
                    await self._change_student_status(trip_id, student, StudentStatus.ON_BUS)
                if (student["status"] == StudentStatus.ON_BUS
                        and route_index <= student["dropoff_route_index"]):
                    await self.websockets.broadcast(
                        (trip_id, student["id"]), location_event(student["id"], location)
                    )
                if (student["status"] == StudentStatus.ON_BUS
                        and route_index >= student["dropoff_route_index"]):
                    await self._change_student_status(
                        trip_id, student, StudentStatus.DROPPED_OFF
                    )

            self._expected_location_index = route_index + 1
            if self._expected_location_index == len(self.route):
                trip["status"] = TripStatus.COMPLETED
                self.active_trip_id = None
                if self.timeout_task is not None:
                    self.timeout_task.cancel()

    async def _change_student_status(
        self, trip_id: str, student: StudentState, status: StudentStatus
    ) -> None:
        if student["status"] == status:
            return
        student["status"] = status
        await self.websockets.broadcast(
            (trip_id, student["id"]), status_event(student["id"], status)
        )

    def _get_trip(self, trip_id: str) -> TripState:
        trip = self.trips.get(trip_id)
        if trip is None:
            raise TripNotFound("Trip not found")
        return trip

    def _drain_location_queue(self) -> None:
        while True:
            try:
                self.location_queue.get_nowait()
                self.location_queue.task_done()
            except asyncio.QueueEmpty:
                return
