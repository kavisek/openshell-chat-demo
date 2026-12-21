"""The database engine and the session dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True, pool_size=5)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """A session from the app's session factory, or 503 if history is disabled."""
    factory: async_sessionmaker[AsyncSession] | None = request.app.state.sessionmaker
    if factory is None:
        raise HTTPException(503, "Chat history is disabled: DATABASE_URL is not set.")
    async with factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
