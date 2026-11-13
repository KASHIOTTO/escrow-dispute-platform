# Test plan

Status: **backend 131 tests passing, 86% line coverage** (CI fails under 80%); **contracts 52 Foundry tests**
(24 JurorCourt, 14 MilestoneEscrow, 14 OrderLifecycle); **2 Playwright journeys** through the real UI.

| Layer | Tools | Where | Covers |
|---|---|---|---|
| Contracts | Foundry (unit + fuzz) | `contracts/test/` | Escrow state machine, order flow (openOrder, later milestones, extension, re-delivery, default settlement), disputes by either party, evidence, several courts on one escrow, appeals, slashing, faucet |
| Unit | pytest | `backend/tests/` | SIWE parser and verifier, JWT, job ids, CID helpers |
| API integration | pytest + httpx + PostgreSQL | `test_api*.py`, `test_auth.py`, `test_marketplace.py` | Auth (wallet, password, throttling), profiles, listings and search, favourites, orders and milestone negotiation, custom offers, chat, notifications, access control, spec endpoints 1-3 |
| Indexer | pytest + fake JSON-RPC node | `test_worker.py`, `test_indexer_disputes.py` | Escrow and court events, idempotent replay, rollback, regression for resolved disputes on catch-up |
| Live chain | pytest + Anvil + the real contracts + Redis/BullMQ | `tests/chain/` (`-m chain`) | Keepers: refund, release, extension, full dispute with slashing, rescans, CLI. Full stack: listing → order → openOrder → milestones → delivery → dispute → evidence → votes → ruling → completion → reviews, with notifications, chat and WebSocket pushes |
| Browser E2E | Playwright (Chromium) | `e2e/tests/pact.spec.ts` | Journey 1: search, order, accept, fund, deliver, chat, approve, review. Journey 2: dispute a seeded delivery, evidence, three jurors commit and reveal, ruling executed, refund received |

## Running

```bash
docker compose up -d db redis                       # PostgreSQL + Redis for the integration layers
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://escrow_user:escrow_pass@localhost:5432/escrow_db
export TEST_REDIS_URL=redis://localhost:6379/15     # database 15 is flushed by the tests
pytest -v --cov=app                                 # everything (needs anvil + forge on PATH for tests/chain)
pytest -m "not chain"                               # skip the live-chain layer
cd ../e2e && npx playwright test                    # browser journeys (needs the DB from step 1 and Foundry)
```

Playwright starts its own Anvil, API and frontend on ports 8545, 8000 and 5173 (stop the compose services using
them first). Tests that need PostgreSQL, Redis or Foundry are skipped when those are missing; CI provides all three.