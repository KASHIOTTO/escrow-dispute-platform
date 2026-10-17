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
