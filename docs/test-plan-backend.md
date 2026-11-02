# Test plan: backend (Milestone 4)

Scope: FastAPI service (auth, read APIs, spec endpoints 1–3, IPFS, WebSocket), indexer, BullMQ keepers, schema.
Status: **127 tests passing**, **93% line coverage** of `backend/app` (spec target for M5: > 80%).
CI enforces `--cov-fail-under=80`.

## Layers

| Layer | Tools | Needs | Where |
|---|---|---|---|
| Unit | pytest | nothing | parsers, token handling, job ids, pure helpers |
| API integration | pytest + httpx (ASGI) | PostgreSQL (`TEST_DATABASE_URL`) | `tests/test_api*.py`, `tests/test_auth.py` |
| Indexer integration | pytest + fake JSON-RPC node | PostgreSQL | `tests/test_worker.py`, `tests/test_indexer_disputes.py` |
| Queue integration | pytest + real Redis + BullMQ | Redis (`TEST_REDIS_URL`) | auth store, notification relay, keeper tests |
| Live chain | pytest + Anvil + Foundry-built contracts | Foundry, PostgreSQL, Redis | `tests/chain/` (`-m chain`) |
| End-to-end (browser) | Playwright | the whole stack | `e2e/tests/happy_path.spec.ts` (now signs in with SIWE) |

Contract test doubles for the live-chain layer: `tests/chain/contracts/MockCourt.sol` (the court surface in
[court-integration.md](court-integration.md)) and `KeeperTestEscrow.sol` (the real `MilestoneEscrow` plus
`executeDefaultSettlement`). `tests/chain/build.py` compiles them with forge.

## Test matrix

| ID | Area | Type | What it verifies | Status |
|---|---|---|---|---|
| B1 | SIWE parser | Unit | EIP-4361 layout incl. viem's byte-exact output, optional fields, 9 malformed variants rejected | Passing |
| B2 | SIWE verifier | Unit | Wrong domain, unsupported chain, other signer, stale / future / expired messages, edited-after-signing messages, malformed signatures | Passing |
| B3 | JWT | Unit | Claims round trip; expired, foreign-secret and `alg=none` tokens rejected | Passing |
| B4 | Nonce store | Unit + Redis | Single use, expiry, revocation (memory and Redis implementations) | Passing |
| B5 | Sign-in API | Integration | Nonce → signed message → JWT; user created; replayed nonce, unknown nonce, phishing domain and impersonation get 401; a failed attempt does not burn the nonce | Passing |
| B6 | Route protection | Integration | No/garbage/Basic credentials → 401 + `WWW-Authenticate`; logout revokes the token | Passing |
| B7 | Profiles | Integration | PATCH validation, null clears, public lookup hides email, 404 unknown wallet | Passing |
| B8 | Spec endpoint 1 | Integration | 201 contract and stored deliverable; byte-exact IPFS forwarding + metadata; JSON (spec) and multipart (file or CID) bodies; all 422 cases; only the contractor (403 client/stranger); 409 unless DEPOSITED; 404 unknown/mismatched ids; waits for the indexer; 502 passthrough; mock-mode + cache; empty file; OpenAPI documents both content types; CORS with Authorization | Passing |
| B9 | Agreement APIs | Integration | Dashboard roles, derived status, rollups, newest first, filters, pagination; agreement page timeline + deliverables (`anchored_on_chain`); juror read access; 403 strangers / other agreements; 404 | Passing |
| B10 | Spec endpoint 2 | Integration | 200 spec contract + ERC-1497 document; contractor and CIDv1 accepted; jurors/strangers 403; validation 422; unknown 404; resolved 409; evidence list visible to parties and jurors only | Passing |
| B11 | Dispute APIs | Integration | Detail: rounds, appealed flag, votes committed/revealed, vote hidden until revealed, evidence count, viewer role; list by role | Passing |
| B12 | Spec endpoint 3 | Integration | Spec fields; active vs past (earlier rounds, resolved); court names; other wallet 403; bad address 422; empty for non-jurors | Passing |
| B13 | IPFS | Integration | Upload requires auth; cache serves bytes with nosniff + CSP sandbox; active content served as a download; uncached → 307 gateway; traversal rejected | Passing |
| B14 | Notifications | Unit + Redis | Hub only delivers to participants, drops oldest when full; WS requires auth; WS streams own events; Redis PUBLISH → API → right socket | Passing |
| B15 | Schema | Integration | `schema.sql` and models build identical catalogs (81 columns, constraints, indexes); `app.db.init` create/apply/reset | Passing |
| B16 | Indexer, escrow events (M3) | Integration | 21 existing tests: sync, replay idempotency, batching/confirmations, rollback without moving the cursor, chain_id isolation, all five escrow events | Passing |
| B17 | Indexer, disputes | Integration | DisputeRaised creates the dispute even though the court's logs come first in the same tx; full lifecycle with appeal; replay never moves a dispute backwards; subcourt from extraData; untrusted courts ignored; timeline with block timestamps; notifications carry participants; Redis outage does not block indexing | Passing |
| B18 | Keeper scheduling | Live chain | Funded milestone → delayed job at the deadline; rescans do not duplicate; untrusted courts ignored | Passing |
| B19 | Keeper: default settlement | Live chain | Undelivered milestone refunded after its deadline (client +1 ETH, keeper pays gas); delivered/approved milestones left alone; current escrow → `unsupported`, no tx | Passing |
| B20 | Keeper: dispute phases | Live chain | WAITING→COMMIT (draw)→REVEAL→APPEAL→RESOLVED driven only by keepers; non-revealer slashed, revealer not; ruling pays the contractor; every execution < 120 s after the deadline | Passing |
| B21 | Keeper robustness | Live chain | Job made stale by a manual advance; job that fires early re-sleeps until the on-chain deadline | Passing |
| B22 | Keeper CLI | Live chain | Scheduler + worker in one process, clean shutdown, `status` output | Passing |
| B23 | Full stack | Live chain E2E | SIWE for 5 wallets → fund 2 milestones → spec 1 upload + on-chain submit → dispute → spec 2 evidence → keepers draw → spec 3 dashboard → commit/reveal → keepers slash + rule → payout; second milestone auto-refunded; WebSocket participants only | Passing |
| B24 | Browser E2E | Playwright | M3 journey with SIWE sign-in and the secured upload (Chromium verified locally; CI runs Chromium, Firefox, WebKit) | Passing |
| B25 | Load / rate limiting | Planned | Auth endpoint rate limits; 1,000 concurrent WS clients | Planned (M5) |
| B26 | Real court | Planned | Re-run B20/B23 with the team's Arbitrator instead of MockCourt | Planned (when the court lands) |

## Running

```bash
docker compose up -d db redis                       # PostgreSQL + Redis for the integration layers
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://escrow_user:escrow_pass@localhost:5432/escrow_db
export TEST_REDIS_URL=redis://localhost:6379/15     # database 15 is flushed by the tests
pytest -v --cov=app                                 # everything (needs anvil + forge on PATH for tests/chain)
pytest -m "not chain"                               # skip the live-chain layer
cd ../e2e && npx playwright test --project=chromium # browser journey (needs the DB from step 1)
```

Without `TEST_DATABASE_URL` / `TEST_REDIS_URL` / Foundry, the dependent tests are skipped and 55 unit tests still
run. CI provides all three, so nothing is skipped there.