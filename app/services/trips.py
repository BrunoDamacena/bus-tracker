import asyncio
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol
from uuid import uuid4

from app.entities.models import Location, StudentDefinition, StudentState, TripState
from app.entities.status import StudentStatus, TripStatus
from app.entities.events import StudentEvent, location_event, status_event
from app.mocks.route import MOCK_ROUTE, STEPS_PER_SEGMENT, interpolate_route, simulate_trip
from app.mocks.students import STUDENT_DEFINITIONS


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
    ) -> None:
        self.mqtt = mqtt_service
        self.websockets = websocket_manager
        self.interval_seconds = interval_seconds
        self.route = interpolate_route(MOCK_ROUTE, STEPS_PER_SEGMENT)
        self.trips: dict[str, TripState] = {}
        self.trip_definitions: dict[str, tuple[StudentDefinition, ...]] = {}
        self.active_trip_id: str | None = None
        self.location_queue: asyncio.Queue[Location] = asyncio.Queue()
        self.simulation_task: asyncio.Task[None] | None = None
        self._expected_location_index = 0
        self._lock = asyncio.Lock()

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
            self.simulation_task = asyncio.create_task(
                simulate_trip(self.mqtt.publish, self.route, self.interval_seconds)
            )
            return self.snapshot(trip_id)

    async def stop(self) -> None:
        async with self._lock:
            task = self.simulation_task
            self.simulation_task = None
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    def snapshot(self, trip_id: str) -> TripState:
        trip = self._get_trip(trip_id)
        location = trip["current_location"]
        return {
            "id": trip["id"],
            "status": trip["status"],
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
            finally:
                self.location_queue.task_done()

    async def _process_location(self, location: Location) -> None:
        async with self._lock:
            if self.active_trip_id is None:
                return

            route_index = self._expected_location_index
            if location != self.route[route_index]:
                return

            trip_id = self.active_trip_id
            trip = self.trips[trip_id]
            trip["current_location"] = location

            for student in trip["students"].values():
                if route_index == student["pickup_route_index"]:
                    await self._change_student_status(trip_id, student, StudentStatus.ON_BUS)
                if student["status"] == StudentStatus.ON_BUS:
                    await self.websockets.broadcast(
                        (trip_id, student["id"]), location_event(student["id"], location)
                    )
                if route_index == student["dropoff_route_index"]:
                    await self._change_student_status(
                        trip_id, student, StudentStatus.DROPPED_OFF
                    )

            self._expected_location_index += 1
            if self._expected_location_index == len(self.route):
                trip["status"] = TripStatus.COMPLETED
                self.active_trip_id = None
                self.simulation_task = None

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
