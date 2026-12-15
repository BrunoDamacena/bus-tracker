"""Composition root: builds the object graph and wires startup/shutdown."""
import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import create_router, register_error_handlers
from app.application.trips import TripController
from app.config import Settings
from app.infrastructure.mqtt import MQTTService
from app.infrastructure.persistence.postgres import PostgresTripRepository, create_engine
from app.infrastructure.websockets import WebSocketManager


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    mqtt = MQTTService(host=settings.mqtt_host, port=settings.mqtt_port)
    websockets = WebSocketManager(
        queue_size=settings.websocket_queue_size,
        send_timeout_seconds=settings.websocket_send_timeout_seconds,
    )
    repository = (
        PostgresTripRepository(create_engine(settings.database_url))
        if settings.database_url
        else None  # the controller falls back to an in-memory repository
    )
    controller = TripController(
        mqtt,
        websockets,
        interval_seconds=settings.simulation_interval_seconds,
        telemetry_timeout_seconds=settings.telemetry_timeout_seconds,
        repository=repository,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        await controller.recover()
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
                    if repository is not None:
                        await repository.dispose()

    app = FastAPI(title="School Bus Live Tracking", lifespan=lifespan)
    app.include_router(create_router(controller, websockets, settings.admin_token))
    register_error_handlers(app)
    return app


app = create_app()
