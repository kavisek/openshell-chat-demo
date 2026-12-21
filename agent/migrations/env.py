"""Runs Alembic migrations against DATABASE_URL, with the async engine."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

import agent.chats.models  # noqa: F401  (registers the tables on Base.metadata)
from agent.config import Settings
from agent.db import Base, make_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    # Tests pass the URL through the Alembic config; otherwise read Settings.
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    database_url = Settings().database_url
    if database_url is None:
        raise SystemExit("Set DATABASE_URL to run migrations.")
    return database_url.get_secret_value()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata,
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    engine = make_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_online())
