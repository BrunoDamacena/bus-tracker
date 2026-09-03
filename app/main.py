import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import create_router, register_error_handlers
from app.core.config import Settings
from app.mqtt.client import MQTTService
from app.services.trips import TripController
from app.websockets.manager import WebSocketManager


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    mqtt = MQTTService(host=settings.mqtt_host, port=settings.mqtt_port)
    websockets = WebSocketManager(
        queue_size=settings.websocket_queue_size,
        send_timeout_seconds=settings.websocket_send_timeout_seconds,
    )
    controller = TripController(
        mqtt,
        websockets,
        interval_seconds=settings.simulation_interval_seconds,
        telemetry_timeout_seconds=settings.telemetry_timeout_seconds,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        mqtt.start(asyncio.get_running_loop(), controller.location_queue)
        consumer = asyncio.create_task(controller.consume_locations())
        try:
            yield
        finally:
            try:
                await controller.stop()
                consumer.cancel()
                try:
                    await consumer
                except asyncio.CancelledError:
                    pass
            finally:
                try:
                    await websockets.stop()
                finally:
                    mqtt.stop()

    app = FastAPI(title="School Bus Live Tracking MVP", lifespan=lifespan)
    app.include_router(create_router(controller, websockets, settings.admin_token))
    register_error_handlers(app)
    return app


app = create_app()
