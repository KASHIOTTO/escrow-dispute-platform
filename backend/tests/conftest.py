import os
import pathlib
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.routes import get_ipfs_pinner
from app.main import app

SCHEMA_SQL = pathlib.Path(__file__).resolve().parents[1] / "app" / "db" / "schema.sql"
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")

requires_db = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="Set TEST_DATABASE_URL=postgresql+asyncpg://... to run PostgreSQL integration tests",
)

TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "")
requires_redis = pytest.mark.skipif(
    not TEST_REDIS_URL, reason="Set TEST_REDIS_URL=redis://localhost:6379/15 to run Redis/BullMQ tests")

SAMPLE_CID = "QmXoypizjW3WknFiJnKLwHCnL72vedxjQkDDP1mXWo6uco"  # from the API spec example


class RecordingPinner:
    """Stands in for app.services.ipfs.pin_file_to_ipfs and records what the endpoint sent."""

    def __init__(self, cid: str = SAMPLE_CID, error: Exception | None = None) -> None:
        self.cid = cid
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, file, metadata=None, *, name=None, client=None) -> str:
        self.calls.append({
            "filename": file.filename,
            "content_type": file.content_type,
            "content": await file.read(),
            "metadata": dict(metadata or {}),
            "name": name,
        })
        if self.error:
            raise self.error
        return self.cid


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def fake_pinner():
    pinner = RecordingPinner()
    app.dependency_overrides[get_ipfs_pinner] = lambda: pinner
    yield pinner
    app.dependency_overrides.pop(get_ipfs_pinner, None)


async def apply_schema_sql(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        raw = await conn.get_raw_connection()
        await raw.driver_connection.execute(SCHEMA_SQL.read_text())  # multi-statement, simple protocol


@pytest.fixture
async def pg_schema():
    """A throwaway PostgreSQL schema; yields an engine whose search_path points at it."""
    schema = f"test_{uuid.uuid4().hex[:12]}"
    admin = create_async_engine(TEST_DATABASE_URL)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": schema}})
    try:
        yield engine, schema
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


# ------------------------------------------------------------------------------------- API + database fixtures
ANVIL_KEYS = {  # Anvil's public dev accounts #0..#5 and #9 (never use on a real network)
    0: "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    1: "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    2: "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a",
    3: "0x7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6",
    4: "0x47e179ec197488593b187f80a00eb0da91f1b9d0b13f8733639f19c30a34926a",
    5: "0x8b3a350cf5c34c9194ca85829a2df0ec3153be0318b5e2d3348e872092edffba",
    9: "0x2a871d0798f97d79848a013d4936a73bf4cc922c825d33c1cf7073dff6d409c6",
}


@pytest.fixture
async def api(pg_schema, monkeypatch):
    """httpx client on the app's event loop, wired to a throwaway schema, plus SIWE login and seeding helpers."""
    import httpx
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.api.deps import get_db
    from app.auth.store import MemoryAuthStore, get_auth_store
    from tests.helpers import ApiHarness

    engine, _schema = pg_schema
    await apply_schema_sql(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    store = MemoryAuthStore()

    async def override_db():
        async with factory() as session:
            yield session

    monkeypatch.setenv("JWT_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("INDEXER_WAIT_SECONDS", "0")
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_store] = lambda: store
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield ApiHarness(http=http, factory=factory, store=store)
    app.dependency_overrides.clear()


@pytest.fixture
async def redis_url():
    """A Redis database for tests (flushed before and after). Skips when TEST_REDIS_URL is unset."""
    if not TEST_REDIS_URL:
        pytest.skip("Set TEST_REDIS_URL=redis://localhost:6379/15 to run Redis/BullMQ tests")
    from redis.asyncio import Redis

    client = Redis.from_url(TEST_REDIS_URL)
    await client.flushdb()
    try:
        yield TEST_REDIS_URL
    finally:
        await client.flushdb()
        await client.aclose()