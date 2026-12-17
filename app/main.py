"""Composition root: builds the object graph and wires startup/shutdown."""
import asyncio
import logging
import secrets
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.auth import TokenService
from app.api.rate_limit import LoginLimiter
from app.api.routes import create_router, register_error_handlers
from app.application.catalog import CatalogService
from app.application.trips import TripController
from app.config import Settings
from app.infrastructure.mqtt import MQTTService
from app.infrastructure.persistence.memory_catalog import MemoryCatalog
from app.infrastructure.persistence.postgres import PostgresTripRepository, create_engine
from app.infrastructure.persistence.postgres_catalog import PostgresCatalog
from app.infrastructure.websockets import WebSocketManager
from app.log_redaction import install as install_log_redaction
from app.seed import seed_demo_data

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    install_log_redaction()
    jwt_secret = settings.jwt_secret
    if jwt_secret is None:
        jwt_secret = secrets.token_urlsafe(32)
        logger.warning("JWT_SECRET is not set: using a random per-process secret, so parent "
                       "tokens stop working when the API restarts")
    tokens = TokenService(jwt_secret, settings.access_token_ttl_seconds)
    limiter = LoginLimiter(
        max_per_account=settings.login_attempts_per_account,
        max_per_address=settings.login_attempts_per_address,
        window_seconds=settings.login_window_seconds,
    )
    mqtt = MQTTService(
        host=settings.mqtt_host, port=settings.mqtt_port,
        username=settings.mqtt_username, password=settings.mqtt_password,
    )
    websockets = WebSocketManager(
        queue_size=settings.websocket_queue_size,
        send_timeout_seconds=settings.websocket_send_timeout_seconds,
    )
    engine = create_engine(settings.database_url) if settings.database_url else None
    repository = PostgresTripRepository(engine) if engine else None  # else: in memory
    # Without a database the catalog lives in memory and starts with the demo data.
    catalog_repository = PostgresCatalog(engine) if engine else MemoryCatalog()
    catalog = CatalogService(catalog_repository)
    controller = TripController(
        mqtt,
        websockets,
        telemetry_timeout_seconds=settings.telemetry_timeout_seconds,
        repository=repository,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        await controller.recover()
        if engine is None:
            await seed_demo_data(catalog_repository)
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
                    if engine is not None:
                        await engine.dispose()

    app = FastAPI(title="School Bus Live Tracking", lifespan=lifespan)
    @app.get("/health", include_in_schema=False)
    async def health() -> JSONResponse:
        checks = {"mqtt": mqtt.is_connected}
        if engine is not None:
            try:
                async with engine.connect() as connection:
                    await asyncio.wait_for(connection.execute(text("SELECT 1")), timeout=2)
                checks["database"] = True
            except Exception:
                checks["database"] = False
        healthy = all(checks.values())
        return JSONResponse(
            {"status": "ok" if healthy else "unavailable", **checks},
            status_code=200 if healthy else 503,
        )

    @app.get("/", include_in_schema=False)
    async def home() -> RedirectResponse:
        return RedirectResponse("/map/")

    # Same origin as the API (no CORS) and under a prefix that cannot shadow any API route.
    app.mount("/map", StaticFiles(directory=STATIC_DIR, html=True), name="map")
    app.include_router(
        create_router(controller, websockets, catalog, settings.admin_token, tokens, limiter)
    )
    register_error_handlers(app)
    return app


app = create_app()
