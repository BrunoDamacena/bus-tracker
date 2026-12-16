"""Catalog rules: referential integrity and trip planning, independent of storage."""
from collections.abc import Sequence

from app.application.ports import CatalogRepository, Store, T
from app.domain.catalog import Bus, Route, Student
from app.domain.errors import CatalogConflict, CatalogInvalid, CatalogNotFound
from app.domain.geo import GEOFENCE_RADIUS_M, fences_overlap
from app.domain.trips import TripPlan, plan_trip


class CatalogService:
    def __init__(self, repository: CatalogRepository) -> None:
        self.repo = repository

    async def create_route(self, route: Route) -> Route:
        if len(route.stops) < 2:
            raise CatalogInvalid("A route needs at least two stops (the last one is the school)")
        if fences_overlap([{"lat": s.lat, "lon": s.lon} for s in route.stops]):
            raise CatalogInvalid(
                f"Stops must be more than {2 * GEOFENCE_RADIUS_M:.0f} m apart so geofences never overlap"
            )
        if await self.repo.routes.get(route.id) is not None:
            raise CatalogConflict(f"Route {route.id} already exists")
        await self.repo.routes.save(route)
        return route

    async def create_bus(self, bus: Bus) -> Bus:
        if await self.repo.buses.get(bus.id) is not None:
            raise CatalogConflict(f"Bus {bus.id} already exists")
        if bus.route_id is not None and await self.repo.routes.get(bus.route_id) is None:
            raise CatalogInvalid(f"Unknown route {bus.route_id}")
        await self.repo.buses.save(bus)
        return bus

    async def create_student(self, student: Student) -> Student:
        if await self.repo.students.get(student.id) is not None:
            raise CatalogConflict(f"Student {student.id} already exists")
        route = await self.repo.routes.get(student.route_id)
        if route is None:
            raise CatalogInvalid(f"Unknown route {student.route_id}")
        if not 0 <= student.pickup_stop <= len(route.stops) - 2:
            raise CatalogInvalid(
                f"pickup_stop must be between 0 and {len(route.stops) - 2} "
                "(the last stop is the school)"
            )
        await self.repo.students.save(student)
        return student

    async def delete_route(self, route_id: str) -> None:
        await self.get_route(route_id)
        if await self.repo.students.on_route(route_id):
            raise CatalogConflict("Route still has students; remove or move them first")
        if any(bus.route_id == route_id for bus in await self.repo.buses.list()):
            raise CatalogConflict("Route is still assigned to a bus")
        await self.repo.routes.delete(route_id)

    async def delete_bus(self, bus_id: str) -> None:
        if not await self.repo.buses.delete(bus_id):
            raise CatalogNotFound("Bus not found")

    async def delete_student(self, student_id: str) -> None:
        if not await self.repo.students.delete(student_id):
            raise CatalogNotFound("Student not found")

    async def list_routes(self) -> Sequence[Route]:
        return await self.repo.routes.list()

    async def list_buses(self) -> Sequence[Bus]:
        return await self.repo.buses.list()

    async def list_students(self) -> Sequence[Student]:
        return await self.repo.students.list()

    async def get_route(self, route_id: str) -> Route:
        return await self._require(self.repo.routes, route_id, "Route")

    async def get_bus(self, bus_id: str) -> Bus:
        return await self._require(self.repo.buses, bus_id, "Bus")

    async def get_student(self, student_id: str) -> Student:
        return await self._require(self.repo.students, student_id, "Student")

    @staticmethod
    async def _require(store: Store[T], entity_id: str, label: str) -> T:
        entity = await store.get(entity_id)
        if entity is None:
            raise CatalogNotFound(f"{label} not found")
        return entity

    async def plan_trip(self, bus_id: str, route_id: str | None) -> TripPlan:
        """Resolve a trip's bus, route and roster from the catalog (before any trip lock)."""
        bus = await self.get_bus(bus_id)
        chosen = route_id or bus.route_id
        if chosen is None:
            raise CatalogInvalid(f"Bus {bus_id} has no default route; pass route_id")
        route = await self.get_route(chosen)
        students = await self.repo.students.on_route(route.id)
        if not students:
            raise CatalogInvalid(f"Route {route.id} has no students")
        return plan_trip(bus_id, route, students)
