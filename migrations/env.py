"""Alembic environment: async engine, URL taken from application settings."""
import asyncio

from alembic import context
from sqlalchemy.engine import Connection

from app.config import Settings
from app.infrastructure.persistence.postgres import create_engine
from app.infrastructure.persistence.tables import Base

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    url = Settings.from_env().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; cannot run migrations.")
    return url


def _run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    engine = create_engine(_database_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_online())
