"""Async engine/session factory built from DATABASE_URL (postgresql+asyncpg://...)."""
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.core.config import env_str


@lru_cache(maxsize=None)
def get_engine(database_url: str | None = None) -> AsyncEngine:
    url = database_url or env_str("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return create_async_engine(url, pool_pre_ping=True)


def get_session_factory(database_url: str | None = None) -> async_sessionmaker:
    return async_sessionmaker(get_engine(database_url), expire_on_commit=False)
