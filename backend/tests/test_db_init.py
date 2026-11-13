"""python -m app.db.init: create the database, apply schema.sql idempotently, reset on request."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.init import init_database, main
from tests.conftest import TEST_DATABASE_URL, requires_db


@requires_db
async def test_creates_applies_and_resets_a_database():
    name = f"escrow_init_{uuid.uuid4().hex[:8]}"
    url = make_url(TEST_DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    admin = create_async_engine(make_url(TEST_DATABASE_URL).set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        await init_database(url, create_database=True)
        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("INSERT INTO users (wallet_address) VALUES ('0x' || repeat('a', 40))"))
            await init_database(url)  # re-applying is a no-op: data survives
            async with engine.connect() as conn:
                assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar() == 1
            await init_database(url, create_database=True, reset=True)  # existing database, reset
            async with engine.connect() as conn:
                assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar() == 0
                tables = (await conn.execute(text(
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"))).scalar()
            assert tables == 19
        finally:
            await engine.dispose()
    finally:
        async with admin.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        await admin.dispose()


def test_cli_guards(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["app.db.init"])
    with pytest.raises(SystemExit):
        main()
    assert "DATABASE_URL is not set" in capsys.readouterr().err
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/x")
    monkeypatch.setattr("sys.argv", ["app.db.init", "--reset"])
    with pytest.raises(SystemExit):
        main()
    assert "--yes" in capsys.readouterr().err