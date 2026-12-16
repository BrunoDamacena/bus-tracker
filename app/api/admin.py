"""Admin CRUD for the catalog (buses, routes, students). Trips snapshot it when they start."""
from collections.abc import Callable

from fastapi import APIRouter, Depends, Response, status

from app.api.schemas import BusBody, RouteBody, StudentBody, StudentView
from app.application.catalog import CatalogService
from app.application.trips import TripController
from app.domain.catalog import Student
from app.domain.errors import CatalogConflict
from app.domain.tokens import hash_token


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
        student = Student(
            body.id, body.name, body.route_id, body.pickup_stop, hash_token(body.parent_token)
        )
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

    return router
