"""Admin CRUD for the catalog (buses, routes, students, guardians). Trips snapshot it when they start."""
import asyncio
from collections.abc import Callable

from fastapi import APIRouter, Depends, Response, status

from app.api.schemas import BusBody, GuardianBody, GuardianView, RouteBody, StudentBody, StudentView
from app.application.catalog import CatalogService
from app.application.trips import TripController
from app.domain.catalog import Student
from app.domain.errors import CatalogConflict
from app.domain.passwords import hash_password


def create_admin_router(
    catalog: CatalogService, controller: TripController, require_admin: Callable[[str], None]
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_admin)])
    no_content = status.HTTP_204_NO_CONTENT

    @router.post("/routes", status_code=status.HTTP_201_CREATED)
    async def create_route(body: RouteBody) -> RouteBody:
        return RouteBody.model_validate(await catalog.create_route(body.to_entity()))

    @router.get("/routes")
    async def list_routes() -> list[RouteBody]:
        return [RouteBody.model_validate(r) for r in await catalog.list_routes()]

    @router.get("/routes/{route_id}")
    async def get_route(route_id: str) -> RouteBody:
        return RouteBody.model_validate(await catalog.get_route(route_id))

    @router.delete("/routes/{route_id}", status_code=no_content)
    async def delete_route(route_id: str) -> Response:
        if controller.is_route_active(route_id):
            raise CatalogConflict("Route has a trip in progress")
        await catalog.delete_route(route_id)
        return Response(status_code=no_content)

    @router.post("/buses", status_code=status.HTTP_201_CREATED)
    async def create_bus(body: BusBody) -> BusBody:
        return BusBody.model_validate(await catalog.create_bus(body.to_entity()))

    @router.get("/buses")
    async def list_buses() -> list[BusBody]:
        return [BusBody.model_validate(b) for b in await catalog.list_buses()]

    @router.get("/buses/{bus_id}")
    async def get_bus(bus_id: str) -> BusBody:
        return BusBody.model_validate(await catalog.get_bus(bus_id))

    @router.delete("/buses/{bus_id}", status_code=no_content)
    async def delete_bus(bus_id: str) -> Response:
        if controller.is_bus_active(bus_id):
            raise CatalogConflict("Bus has a trip in progress")
        await catalog.delete_bus(bus_id)
        return Response(status_code=no_content)

    @router.post("/students", status_code=status.HTTP_201_CREATED)
    async def create_student(body: StudentBody) -> StudentView:
        student = Student(body.id, body.name, body.route_id, body.pickup_stop)
        return StudentView.model_validate(await catalog.create_student(student))

    @router.get("/students")
    async def list_students() -> list[StudentView]:
        return [StudentView.model_validate(s) for s in await catalog.list_students()]

    @router.get("/students/{student_id}")
    async def get_student(student_id: str) -> StudentView:
        return StudentView.model_validate(await catalog.get_student(student_id))

    @router.delete("/students/{student_id}", status_code=no_content)
    async def delete_student(student_id: str) -> Response:
        await catalog.delete_student(student_id)
        return Response(status_code=no_content)

    @router.post("/guardians", status_code=status.HTTP_201_CREATED)
    async def create_guardian(body: GuardianBody) -> GuardianView:
        # scrypt is deliberately slow: keep it off the event loop that serves telemetry.
        password_hash = await asyncio.to_thread(hash_password, body.password)
        return GuardianView.model_validate(
            await catalog.create_guardian(body.to_entity(password_hash))
        )

    @router.get("/guardians")
    async def list_guardians() -> list[GuardianView]:
        return [GuardianView.model_validate(g) for g in await catalog.list_guardians()]

    @router.get("/guardians/{guardian_id}")
    async def get_guardian(guardian_id: str) -> GuardianView:
        return GuardianView.model_validate(await catalog.get_guardian(guardian_id))

    @router.delete("/guardians/{guardian_id}", status_code=no_content)
    async def delete_guardian(guardian_id: str) -> Response:
        await catalog.delete_guardian(guardian_id)
        return Response(status_code=no_content)

    @router.put("/guardians/{guardian_id}/students/{student_id}")
    async def link_student(guardian_id: str, student_id: str) -> GuardianView:
        return GuardianView.model_validate(await catalog.link_student(guardian_id, student_id))

    @router.delete("/guardians/{guardian_id}/students/{student_id}", status_code=no_content)
    async def unlink_student(guardian_id: str, student_id: str) -> Response:
        await catalog.unlink_student(guardian_id, student_id)
        return Response(status_code=no_content)

    return router
