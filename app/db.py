from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession


def create_engine(database_url: str) -> AsyncEngine:
    # pool_pre_ping drops dead connections (e.g. after a Postgres restart).
    return create_async_engine(database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False keeps loaded attributes usable after commit,
    # so services can return objects that FastAPI then serializes.
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One database session per request, closed after the response is sent."""
    async with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def is_unique_violation(exc: IntegrityError) -> bool:
    """True only for duplicate-key errors (Postgres SQLSTATE 23505).

    Other integrity errors (e.g. foreign keys) are bugs and must not be
    reported to the client as a 409 conflict.
    """
    return getattr(exc.orig, "sqlstate", None) == "23505"
