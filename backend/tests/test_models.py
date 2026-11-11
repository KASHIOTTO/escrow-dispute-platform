from sqlalchemy import Numeric, String, Text, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateTable

from app.db.models import Base
from tests.conftest import TEST_DATABASE_URL, apply_schema_sql, requires_db

EXPECTED_TABLES = {"users", "agreements", "milestones", "disputes", "dispute_evidence", "voting_rounds",
                   "milestone_submissions", "juror_draws", "chain_events", "chain_cursors", "services", "favorites",
                   "orders", "order_milestones", "order_events", "conversations", "messages", "reviews",
                   "notifications"}

def test_models_cover_every_schema_table():
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_every_primary_key_is_server_generated_uuid():
    for table in Base.metadata.tables.values():
        (pk,) = table.primary_key.columns
        assert isinstance(pk.type, UUID), table.name
        assert "gen_random_uuid()" in str(pk.server_default.arg), table.name


def test_key_column_types_match_schema_sql():
    tables = Base.metadata.tables
    for table, column in [("agreements", "onchain_agreement_id"), ("milestones", "amount_wei"),
                          ("disputes", "arbitrator_dispute_id"), ("juror_draws", "slashed_amount")]:
        col_type = tables[table].c[column].type
        assert isinstance(col_type, Numeric) and (col_type.precision, col_type.scale) == (78, 0)
    assert tables["users"].c.wallet_address.type.length == 42
    assert tables["milestones"].c.submission_ipfs_hash.type.length == 68
    assert isinstance(tables["dispute_evidence"].c.description.type, Text)
    assert isinstance(tables["agreements"].c.status.type, String)


def test_ddl_contains_named_constraints_and_defaults():
    ddl = {name: str(CreateTable(table).compile(dialect=postgresql.dialect()))
           for name, table in Base.metadata.tables.items()}
    assert "CONSTRAINT unique_agreement_milestone UNIQUE (agreement_id, milestone_index)" in ddl["milestones"]
    assert "CONSTRAINT unique_dispute_round UNIQUE (dispute_id, round_index)" in ddl["voting_rounds"]
    assert "ON DELETE CASCADE" in ddl["milestones"]
    assert "DEFAULT 'CREATED'" in ddl["agreements"]
    assert "DEFAULT 'INITIALIZED'" in ddl["milestones"]
    assert "DEFAULT 'WAITING'" in ddl["disputes"]
    assert any(index.name == "idx_users_wallet" for index in Base.metadata.tables["users"].indexes)
    assert ("CONSTRAINT unique_arbitrator_dispute UNIQUE (chain_id, arbitrator_address, arbitrator_dispute_id)"
            in ddl["disputes"])
    assert "CONSTRAINT unique_round_juror UNIQUE (dispute_id, round_index, juror_id)" in ddl["juror_draws"]
    assert "CONSTRAINT unique_chain_log UNIQUE (chain_id, tx_hash, log_index)" in ddl["chain_events"]
    assert "DEFAULT '{}'::jsonb" in ddl["chain_events"]  


COLUMNS_SQL = text("""
    SELECT table_name, column_name, data_type, character_maximum_length, numeric_precision,
           numeric_scale, is_nullable, column_default
    FROM information_schema.columns WHERE table_schema = :schema ORDER BY table_name, column_name
""")
CONSTRAINTS_SQL = text("""
    SELECT c.conrelid::regclass::text AS table_name, c.contype, pg_get_constraintdef(c.oid) AS definition
    FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
    WHERE n.nspname = :schema ORDER BY 1, 2, 3
""")
INDEXES_SQL = text("SELECT tablename, indexname FROM pg_indexes WHERE schemaname = :schema ORDER BY 1, 2")


async def _describe(engine, schema):
    async with engine.connect() as conn:
        return {
            "columns": [tuple(row) for row in await conn.execute(COLUMNS_SQL, {"schema": schema})],
            "constraints": [tuple(row) for row in await conn.execute(CONSTRAINTS_SQL, {"schema": schema})],
            "indexes": [tuple(row) for row in await conn.execute(INDEXES_SQL, {"schema": schema})],
        }


@requires_db
async def test_models_create_the_same_database_schema_as_schema_sql(pg_schema):
    """Builds schema.sql and Base.metadata.create_all side by side and diffs the catalogs."""
    sql_engine, sql_schema = pg_schema
    await apply_schema_sql(sql_engine)

    orm_schema = sql_schema + "_orm"
    admin = create_async_engine(TEST_DATABASE_URL)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{orm_schema}"'))
    orm_engine = create_async_engine(TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": orm_schema}})
    try:
        async with orm_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        from_sql = await _describe(sql_engine, sql_schema)
        from_orm = await _describe(orm_engine, orm_schema)
    finally:
        await orm_engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{orm_schema}" CASCADE'))
        await admin.dispose()

    assert from_orm["columns"] == from_sql["columns"]
    assert from_orm["constraints"] == from_sql["constraints"]
    assert from_orm["indexes"] == from_sql["indexes"]
    assert len(from_sql["columns"]) == 201
