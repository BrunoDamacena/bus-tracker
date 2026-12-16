import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

from app.application.ports import (
    BusDispatcher,
    StudentEventBroadcaster,
    TripRepository,
)
from app.domain.errors import BrokerUnavailable, StudentNotFound, TripInProgress, TripNotFound
from app.domain.events import trip_status_event
from app.domain.models import Location, StudentDefinition, StudentState, Telemetry, TripState
from app.domain.status import FAILURE_INTERRUPTED, TripStatus
from app.domain.tokens import token_matches
from app.domain.trips import TripPlan, apply_location, build_trip
from app.infrastructure.persistence.memory import InMemoryTripRepository

logger = logging.getLogger(__name__)


@dataclass
class ActiveTrip:
    """Live bookkeeping for the one trip a bus is currently driving."""

    trip_id: str
    bus_id: str
    route_id: str
    stops: tuple[Location, ...]
    last_progress: float
    expected_index: int = 0  # the next acceptable telemetry sequence
    next_stop: int = 0  # geofence cursor: the first stop the bus has not reached yet
    timeout_task: asyncio.Task[None] | None = None


class TripController:
    def __init__(
        self,
        bus_dispatcher: BusDispatcher,
        websocket_manager: StudentEventBroadcaster,
        telemetry_timeout_seconds: float = 10.0,
        repository: TripRepository | None = None,
        persistence_timeout_seconds: float = 2.0,
    ) -> None:
        self.repository: TripRepository = repository or InMemoryTripRepository()
        self.persistence_timeout_seconds = persistence_timeout_seconds
        self.startup_timeout_seconds = 15.0  # fail fast if the database is unreachable at boot
        self.dispatcher = bus_dispatcher
        self.websockets = websocket_manager
        self.telemetry_timeout_seconds = telemetry_timeout_seconds
        self.trips: dict[str, TripState] = {}
        self.trip_definitions: dict[str, tuple[StudentDefinition, ...]] = {}
        # One active trip per bus, keyed by bus id; buses run concurrently.
        self.active: dict[str, ActiveTrip] = {}
        self.location_queue: asyncio.Queue[Telemetry] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def _track_task(self, task: asyncio.Task[None]) -> asyncio.Task[None]:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def active_trip(self, trip_id: str) -> ActiveTrip | None:
        trip = self.trips.get(trip_id)
        active = self.active.get(trip["bus_id"]) if trip else None
        return active if active is not None and active.trip_id == trip_id else None

    async def start(self, plan: TripPlan) -> TripState:
        """Start a trip from a plan snapshotted from the catalog (resolved before taking the lock)."""
        async with self._lock:
            if self.is_bus_active(plan.bus_id):
                raise TripInProgress(f"Bus {plan.bus_id} already has a trip in progress")
            if self.is_route_active(plan.route_id):
                raise TripInProgress(f"Route {plan.route_id} already has a trip in progress")
            if not self.dispatcher.is_connected:
                raise BrokerUnavailable("MQTT broker is not connected")

            trip_id = str(uuid4())
            # Telemetry is processed under this same lock, so even an instant reply
            # from the bus cannot overtake the registration below.
            try:
                self.dispatcher.dispatch_trip(plan.bus_id, trip_id, plan.stops)
            except Exception as error:
                logger.exception("Could not dispatch trip %s to %s", trip_id, plan.bus_id)
                raise BrokerUnavailable("Could not dispatch the trip to the bus") from error

            self.trips[trip_id] = build_trip(trip_id, plan.definitions, plan.bus_id, plan.route_id)
            self.trip_definitions[trip_id] = plan.definitions
            active = ActiveTrip(
                trip_id, plan.bus_id, plan.route_id, plan.stops,
                asyncio.get_running_loop().time(),
            )
            self.active[plan.bus_id] = active
            active.timeout_task = self._track_task(asyncio.create_task(self._watch_telemetry(active)))
            await self._persist(trip_id)
            return self.snapshot(trip_id)

    def is_bus_active(self, bus_id: str) -> bool:
        return bus_id in self.active

    def is_route_active(self, route_id: str) -> bool:
        return any(a.route_id == route_id for a in self.active.values())

    async def recover(self) -> None:
        """Fail trips a previous process left IN_PROGRESS: nothing is tracking them any more."""
        count = await asyncio.wait_for(
            self.repository.fail_interrupted(), timeout=self.startup_timeout_seconds
        )
        if count:
            logger.warning("Marked %s interrupted trip(s) as FAILED/%s", count, FAILURE_INTERRUPTED)

    async def load_trip(self, trip_id: str) -> None:
        """Read-through: bring a persisted trip into memory so sync accessors can serve it."""
        if trip_id in self.trips:
            return
        try:
            stored = await asyncio.wait_for(
                self.repository.get(trip_id), timeout=self.persistence_timeout_seconds
            )
        except Exception:
            logger.exception("Could not load trip %s from the repository", trip_id)
            return
        if stored is not None and trip_id not in self.trips:
            self.trips[trip_id], self.trip_definitions[trip_id] = stored

    async def _persist(self, trip_id: str) -> None:
        # Memory is the source of truth for the active trip; history is best-effort
        # so a database outage degrades durability, not live tracking.
        try:
            await asyncio.wait_for(
                self.repository.save(self.snapshot(trip_id), self.trip_definitions[trip_id]),
                timeout=self.persistence_timeout_seconds,
            )
        except Exception:
            logger.exception("Could not persist trip %s", trip_id)

    async def stop(self) -> None:
        async with self._lock:
            tasks = list(self._tasks)
            for task in tasks:
                task.cancel()
        # Never await a task under the lock: its failure cleanup may need it.
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _watch_telemetry(self, active: ActiveTrip) -> None:
        while self.active.get(active.bus_id) is active:
            remaining = (active.last_progress + self.telemetry_timeout_seconds
                         - asyncio.get_running_loop().time())
            if remaining > 0:
                await asyncio.sleep(remaining)
            else:
                await self._fail_trip(active.trip_id, "TELEMETRY_TIMEOUT", check_timeout=True)
                return

    async def _fail_trip(
        self, trip_id: str, reason: str, *, check_timeout: bool = False
    ) -> None:
        async with self._lock:
            active = self.active_trip(trip_id)
            if active is None:
                return
            if check_timeout and (
                asyncio.get_running_loop().time() - active.last_progress
                < self.telemetry_timeout_seconds
            ):
                # Progress may have arrived while waiting for the state lock.
                active.timeout_task = self._track_task(
                    asyncio.create_task(self._watch_telemetry(active))
                )
                return
            trip = self.trips[trip_id]
            trip["status"] = TripStatus.FAILED
            trip["failure_reason"] = reason
            watchdog = active.timeout_task
            tasks = [watchdog] if watchdog is not None and watchdog is not asyncio.current_task() else []
            for task in tasks:
                task.cancel()
            del self.active[active.bus_id]
            event = trip_status_event(trip_id, TripStatus.FAILED, reason)
            student_ids = list(trip["students"])
            await self._persist(trip_id)
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.warning("Trip %s failed: %s", trip_id, reason)
        # Failure notification must not keep the bus occupied; each send is time-boxed.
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
            "bus_id": trip["bus_id"],
            "route_id": trip["route_id"],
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
        return definition is not None and token_matches(
            parent_token, definition["parent_token_hash"]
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
            active = self.active_trip(telemetry["trip_id"])
            # A bus may only report on its own current trip.
            if active is None or telemetry["bus_id"] != active.bus_id:
                return

            location = {"lat": telemetry["lat"], "lon": telemetry["lon"]}
            sequence = telemetry["sequence"]
            # Sequence only orders a trip's fixes; where the bus is comes from the geofences.
            if type(sequence) is not int or sequence < active.expected_index:
                return

            trip_id = active.trip_id
            if sequence > active.expected_index:
                logger.warning("Trip %s skipped telemetry sequences %s through %s",
                               trip_id, active.expected_index, sequence - 1)
            trip = self.trips[trip_id]
            active.last_progress = asyncio.get_running_loop().time()

            emitted, active.next_stop = apply_location(
                trip, active.stops, active.next_stop, location
            )
            for student_id, event in emitted:
                await self.websockets.broadcast((trip_id, student_id), event)

            active.expected_index = sequence + 1
            completed = active.next_stop == len(active.stops)  # the bus reached the school
            if completed:
                trip["status"] = TripStatus.COMPLETED
                del self.active[active.bus_id]
                if active.timeout_task is not None:
                    active.timeout_task.cancel()
            if completed or any(event["type"] == "student_status" for _, event in emitted):
                await self._persist(trip_id)

    def _get_trip(self, trip_id: str) -> TripState:
        trip = self.trips.get(trip_id)
        if trip is None:
            raise TripNotFound("Trip not found")
        return trip
