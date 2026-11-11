"""Apply schema.sql to DATABASE_URL (for databases not created by docker compose, e.g. the Playwright E2E database).

    python -m app.db.init                       # create missing tables
    python -m app.db.init --create-database     # also CREATE DATABASE if it does not exist
    python -m app.db.init --reset --yes         # drop this app's tables first (destroys their data)
"""
from __future__ import annotations
import argparse
import asyncio
import pathlib
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from app.core.config import env_str

SCHEMA_SQL = pathlib.Path(__file__).with_name("schema.sql")
# Children first, so DROP never trips over a foreign key.
TABLES = ("notifications", "reviews", "messages", "conversations", "order_events", "order_milestones", "orders",
          "favorites", "services", "chain_cursors", "chain_events", "juror_draws", "voting_rounds",
          "dispute_evidence", "disputes", "milestone_submissions", "milestones", "agreements", "users")


async def init_database(database_url: str, *, create_database: bool = False, reset: bool = False) -> None:
    url = make_url(database_url)
    if create_database:
        admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                exists = (await conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                             {"name": url.database})).scalar()
                if not exists:
                    await conn.execute(text(f'CREATE DATABASE "{url.database}"'))
        finally:
            await admin.dispose()

    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            raw = await conn.get_raw_connection()
            if reset:
                await raw.driver_connection.execute(
                    "".join(f"DROP TABLE IF EXISTS {table} CASCADE;" for table in TABLES))
            await raw.driver_connection.execute(SCHEMA_SQL.read_text())  # multi-statement, simple protocol
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.db.init", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create-database", action="store_true")
    parser.add_argument("--reset", action="store_true", help="drop the app's tables first")
    parser.add_argument("--yes", action="store_true", help="confirm --reset")
    args = parser.parse_args()
    database_url = env_str("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is not set")
    if args.reset and not args.yes:
        parser.error("--reset drops every table of this app; add --yes to confirm")
    asyncio.run(init_database(database_url, create_database=args.create_database, reset=args.reset))
    print(f"Schema applied to {make_url(database_url).render_as_string(hide_password=True)}")


if __name__ == "__main__":
    main()