import asyncio
import secrets

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse

from app.api.schemas import StartTripRequest
from app.application.trips import TripController
from app.domain.buses import DEFAULT_BUS_ID
from app.domain.errors import BrokerUnavailable, StudentNotFound, TripInProgress, TripNotFound
from app.domain.events import status_event, trip_status_event
from app.domain.models import StudentDefinition, StudentState, TripState
from app.domain.status import TripStatus
from app.infrastructure.websockets import WebSocketManager
from app.simulation.roster import STUDENT_DEFINITIONS, build_student_definition


def definitions_from_request(
    request: StartTripRequest | None,
) -> tuple[StudentDefinition, ...]:
    if request is None or request.students is None:
        return STUDENT_DEFINITIONS
    ids = [student.id for student in request.students]
    if len(ids) != len(set(ids)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Student IDs must be unique"
        )
    return tuple(
        build_student_definition(
            student.id, student.name, student.parent_token, student.pickup_waypoint_index
        )
        for student in request.students
    )


def register_error_handlers(app: FastAPI) -> None:
    status_codes = {
        TripInProgress: 409,
        BrokerUnavailable: 503,
        TripNotFound: 404,
        StudentNotFound: 404,
    }

    async def handle_trip_error(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status_codes[type(error)], content={"detail": str(error)}
        )

    for error_type in status_codes:
        app.add_exception_handler(error_type, handle_trip_error)


def create_router(
    controller: TripController, websockets: WebSocketManager, admin_token: str
) -> APIRouter:
    router = APIRouter()

    def require_admin(x_admin_token: str = Header(alias="X-Admin-Token")) -> None:
        if not secrets.compare_digest(admin_token, x_admin_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required"
            )

    @router.post("/trips", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
    async def start_trip(request: StartTripRequest | None = None) -> TripState:
        bus_id = request.bus_id if request is not None else DEFAULT_BUS_ID
        return await controller.start(definitions_from_request(request), bus_id)

    @router.get("/trips/{trip_id}", dependencies=[Depends(require_admin)])
    async def get_trip(trip_id: str) -> TripState:
        await controller.load_trip(trip_id)
        return controller.snapshot(trip_id)

    @router.get("/trips/{trip_id}/students/{student_id}")
    async def get_student(
        trip_id: str,
        student_id: str,
        x_parent_token: str = Header(alias="X-Parent-Token"),
    ) -> StudentState:
        await controller.load_trip(trip_id)
        if not controller.parent_is_authorized(trip_id, student_id, x_parent_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this student"
            )
        return controller.student_snapshot(trip_id, student_id)

    @router.websocket("/trips/{trip_id}/students/{student_id}/location")
    async def student_location(
        websocket: WebSocket,
        trip_id: str,
        student_id: str,
        parent_token: str,
    ) -> None:
        await controller.load_trip(trip_id)
        if not controller.parent_is_authorized(trip_id, student_id, parent_token):
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION, reason="Not authorized for this student"
            )
            return

        key = (trip_id, student_id)
        sender = None
        receiver = None
        try:
            await websockets.accept(websocket)
            async with controller.student_subscription(trip_id, student_id) as student:
                sender = await websockets.connect(
                    key, websocket, status_event(student_id, student["status"])
                )
                trip = controller.snapshot(trip_id)
                if trip["status"] == TripStatus.FAILED:
                    websockets.send(key, websocket, trip_status_event(
                        trip_id, trip["status"], trip["failure_reason"]
                    ))
            async def receive_messages() -> None:
                while True:
                    await websocket.receive_text()

            receiver = asyncio.create_task(receive_messages())
            done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                await task
        except (TimeoutError, WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            websockets.disconnect(key, websocket)
            if receiver is not None:
                receiver.cancel()
            try:
                await asyncio.gather(*(task for task in (sender, receiver) if task is not None),
                                     return_exceptions=True)
            except asyncio.CancelledError:
                # The ASGI server may cancel the handler during disconnect.
                # Remaining sender cleanup is bounded and tracked by the manager.
                pass

    return router
