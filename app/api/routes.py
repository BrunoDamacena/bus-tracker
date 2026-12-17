import asyncio
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.security.utils import get_authorization_scheme_param

from app.api.admin import create_admin_router
from app.api.auth import InvalidToken, TokenService, admin_dependency, unauthorized
from app.api.rate_limit import LoginLimiter, TooManyAttempts
from app.api.schemas import ChildView, LoginRequest, StartTripRequest, TokenResponse
from app.application.catalog import CatalogService
from app.application.trips import TripController
from app.domain.catalog import Guardian
from app.domain.errors import (
    BrokerUnavailable,
    CatalogConflict,
    CatalogInvalid,
    CatalogNotFound,
    StudentNotFound,
    TripInProgress,
    TripNotFound,
)
from app.domain.events import status_event, trip_status_event
from app.domain.models import StudentState, TripState
from app.domain.passwords import verify_login
from app.domain.status import TripStatus
from app.infrastructure.websockets import WebSocketManager

# scrypt is deliberately expensive; beyond this many at once, shed load instead of queueing.
MAX_CONCURRENT_PASSWORD_CHECKS = 4


def register_error_handlers(app: FastAPI) -> None:
    status_codes = {
        TripInProgress: 409,
        BrokerUnavailable: 503,
        TripNotFound: 404,
        StudentNotFound: 404,
        CatalogNotFound: 404,
        CatalogConflict: 409,
        CatalogInvalid: 422,
    }

    async def handle_trip_error(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status_codes[type(error)], content={"detail": str(error)}
        )

    for error_type in status_codes:
        app.add_exception_handler(error_type, handle_trip_error)


def create_router(
    controller: TripController,
    websockets: WebSocketManager,
    catalog: CatalogService,
    admin_token: str,
    tokens: TokenService,
    limiter: LoginLimiter,
) -> APIRouter:
    router = APIRouter()
    require_admin = admin_dependency(admin_token)
    router.include_router(create_admin_router(catalog, controller, require_admin))

    @router.post("/trips", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
    async def start_trip(request: StartTripRequest | None = None) -> TripState:
        request = request or StartTripRequest()
        # Read the catalog before the controller's lock: a slow query must not stall other buses.
        plan = await catalog.plan_trip(request.bus_id, request.route_id)
        return await controller.start(plan)

    @router.get("/trips/{trip_id}", dependencies=[Depends(require_admin)])
    async def get_trip(trip_id: str) -> TripState:
        await controller.load_trip(trip_id)
        return controller.snapshot(trip_id)

    bearer = HTTPBearer(auto_error=False)

    async def guardian_for(token: str | None) -> tuple[Guardian, float]:
        """Verify the token, then load the guardian: deleted accounts stop working at once.

        Returns the guardian and the seconds the token remains valid.
        """
        if not token:
            raise unauthorized()
        try:
            claims = tokens.verify(token)
        except InvalidToken:
            raise unauthorized("Invalid or expired token") from None
        guardian = await catalog.find_guardian(claims.guardian_id)
        if guardian is None:
            raise unauthorized("Invalid or expired token")
        return guardian, tokens.seconds_left(claims)

    def require_link(guardian: Guardian, student_id: str) -> None:
        if student_id not in guardian.student_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this student"
            )

    async def current_guardian(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Guardian:
        return (await guardian_for(credentials.credentials if credentials else None))[0]

    password_checks = 0

    @router.post("/auth/login")
    async def login(body: LoginRequest, request: Request) -> TokenResponse:
        nonlocal password_checks
        if password_checks >= MAX_CONCURRENT_PASSWORD_CHECKS:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Too busy, try again",
                headers={"Retry-After": "1"},
            )
        # Behind a proxy this is the real client only because Uvicorn trusts its forwarded header.
        address = request.client.host if request.client else "unknown"
        try:
            attempt = limiter.start(address, body.email)  # before any database or scrypt work
        except TooManyAttempts as error:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(error),
                headers={"Retry-After": str(error.retry_after)},
            ) from None
        password_checks += 1
        try:
            guardian = await catalog.find_guardian_by_email(body.email)
            # In a thread, so scrypt never blocks the event loop; an unknown email costs the same
            # as a wrong password and returns the same message.
            valid = await asyncio.to_thread(
                verify_login, body.password, guardian.password_hash if guardian else None
            )
        finally:
            password_checks -= 1
        if guardian is None or not valid:
            raise unauthorized("Invalid email or password")
        limiter.succeeded(attempt)
        return TokenResponse(
            access_token=tokens.issue(guardian.id), expires_in=tokens.ttl_seconds
        )

    @router.get("/me/students")
    async def my_students(
        guardian: Annotated[Guardian, Depends(current_guardian)],
    ) -> list[ChildView]:
        children = await catalog.students_of(guardian)
        return [
            ChildView(
                id=s.id, name=s.name, route_id=s.route_id, pickup_stop=s.pickup_stop,
                active_trip_id=controller.active_trip_id_on_route(s.route_id),
            )
            for s in children
        ]

    @router.get("/trips/{trip_id}/students/{student_id}")
    async def get_student(
        trip_id: str,
        student_id: str,
        guardian: Annotated[Guardian, Depends(current_guardian)],
    ) -> StudentState:
        # Authorize before touching the trip, so an unlinked guardian learns nothing about it.
        require_link(guardian, student_id)
        await controller.load_trip(trip_id)
        return controller.student_snapshot(trip_id, student_id)

    @router.websocket("/trips/{trip_id}/students/{student_id}/location")
    async def student_location(
        websocket: WebSocket,
        trip_id: str,
        student_id: str,
    ) -> None:
        # Browsers cannot set headers on a WebSocket, so the token may also be a query parameter.
        scheme, header_token = get_authorization_scheme_param(websocket.headers.get("authorization"))
        token = header_token if scheme.lower() == "bearer" else websocket.query_params.get("access_token")
        try:
            guardian, seconds_left = await guardian_for(token)
            require_link(guardian, student_id)
        except HTTPException:
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION, reason="Not authorized for this student"
            )
            return
        await controller.load_trip(trip_id)
        try:
            controller.student_snapshot(trip_id, student_id)
        except (TripNotFound, StudentNotFound):
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION, reason="Student is not on this trip"
            )
            return

        key = (trip_id, student_id)
        sender = None
        receiver = None
        expiry = None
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
            # An open socket must not outlive the token that opened it.
            expiry = asyncio.create_task(asyncio.sleep(seconds_left))
            done, _ = await asyncio.wait(
                (sender, receiver, expiry), return_when=asyncio.FIRST_COMPLETED
            )
            if expiry in done:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Token expired")
            for task in done:
                await task
        except (TimeoutError, WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            websockets.disconnect(key, websocket)
            for pending in (receiver, expiry):
                if pending is not None:
                    pending.cancel()
            try:
                await asyncio.gather(
                    *(task for task in (sender, receiver, expiry) if task is not None),
                    return_exceptions=True,
                )
            except asyncio.CancelledError:
                # The ASGI server may cancel the handler during disconnect.
                # Remaining sender cleanup is bounded and tracked by the manager.
                pass

    return router
