# Backend

FastAPI API, chain indexer and BullMQ keepers (Python 3.11). Docs: [API reference](../docs/api-reference.md),
[keepers](../docs/keepers.md), [court integration contract](../docs/court-integration.md),
[test plan](../docs/test-plan-backend.md).

| Process | Command | What it does |
|---|---|---|
| API | `uvicorn app.main:app` | SIWE + JWT auth, read APIs, spec endpoints 1–3, IPFS upload/cache, WebSocket notifications |
| Indexer | `python -m app.indexer.worker` | Mirrors escrow + court events into PostgreSQL (`chain_events` timeline), publishes notifications to Redis |
| Keepers | `python -m app.keepers` | BullMQ jobs that call `executePhaseTransition`, `slashUnrevealedJurors`, `executeDefaultSettlement` at deadlines |
| Schema | `python -m app.db.init [--create-database] [--reset --yes]` | Applies `app/db/schema.sql` to `DATABASE_URL` (Docker does this automatically on a new volume) |

`docker compose up --build` runs all of them. **After pulling these changes, recreate the dev database once**:
`docker compose down -v` (new tables and columns; `schema.sql` only runs on an empty volume).

Layout: `app/api` (routers, schemas, dependencies), `app/auth` (EIP-4361, JWT, nonce store), `app/chain/abi.py`
(escrow + court ABIs), `app/indexer`, `app/keepers`, `app/services` (IPFS, access control), `app/db`.

Tests: see the test plan. Quick start:

```bash
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql+asyncpg://escrow_user:escrow_pass@localhost:5432/escrow_db \
TEST_REDIS_URL=redis://localhost:6379/15 pytest --cov=app
```