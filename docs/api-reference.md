# Backend API reference

FastAPI service, base URL `http://localhost:8000`. Interactive docs with every schema: `/docs` (Swagger UI, has an
**Authorize** button for the JWT) and `/openapi.json`. Wei amounts are **decimal strings** (they overflow
JavaScript numbers); ids are UUIDs derived from on-chain ids (`backend/app/core/ids.py`, mirrored in
`frontend/src/lib/ids.ts`).

## Authentication: Sign-In with Ethereum → JWT

```
GET  /api/v1/auth/nonce                      -> {nonce, issued_at, expires_at}           (public)
     wallet signs an EIP-4361 message containing the nonce (personal_sign)
POST /api/v1/auth/verify {message, signature} -> {access_token, token_type: "bearer", expires_at, address, user_id, chain_id}
POST /api/v1/auth/logout                      -> 204 (revokes the token)
```

Send `Authorization: Bearer <access_token>` on every other `/api/v1` route; otherwise `401` with
`WWW-Authenticate: Bearer`. The frontend helper is `frontend/src/lib/auth.ts` (`ensureSession`).

`/auth/verify` checks, in order: EIP-4361 format; `domain` ∈ `SIWE_DOMAINS` (anti-phishing); chain ∈
`SIWE_CHAIN_IDS`; issued-at not in the future and not older than `SIWE_MAX_AGE_SECONDS`; expiration / not-before;
the signature recovers to the message's address; finally the nonce is consumed (single use, `SIWE_NONCE_TTL_SECONDS`).
A failed attempt never burns the nonce. The wallet's `users` row is created on first sign-in.

JWT: HS256 with `JWT_SECRET`, claims `sub` (address), `uid`, `chain_id`, `jti`, `iat`, `exp` (`JWT_TTL_SECONDS`,
default 12 h), `iss=escrow-backend`, `aud=escrow-frontend`.

## Who can see what

| Resource | Client | Contractor | Drawn juror | Anyone signed in |
|---|---|---|---|---|
| Agreement page, milestone, deliverables | read | read | read (agreements whose dispute they judge) | 403 |
| Submit deliverable | 403 | **write** (milestone DEPOSITED) | 403 | 403 |
| Dispute page, rounds, evidence list | read | read | read | 403 |
| Submit evidence | **write** | **write** | 403 | 403 |
| Juror dashboard `/juror/{wallet}` | own wallet only | own wallet only | own wallet only | own wallet only |
| Public profile `/users/{wallet}` | read | read | read | read |

`404` means not indexed yet (or unknown); `409` means the on-chain state does not allow the action.

## Endpoints

### Users
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/users/me` | Own profile incl. email |
| PATCH | `/api/v1/users/me` | `{username?, email?}`; `null` clears. Username: 3–50 of `A-Za-z0-9_.-` |
| GET | `/api/v1/users/{wallet_address}` | `{wallet_address, username}` |

### Agreements (dashboard + agreement page)
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/agreements?role=any|client|contractor&status=&limit=20&offset=0` | Caller's agreements, newest first. Each item: `role`, `status` (`CREATED`, `ACTIVE`, `IN_DISPUTE`, `COMPLETED`, derived from milestones), parties, `total_amount_wei`, `milestone_states` counts, `next_deadline` |
| GET | `/api/v1/agreements/{agreement_id}` | Everything above plus `milestones[]` (state, amount, deadline, on-chain CID, `deliverables[]` with `anchored_on_chain`, `dispute` summary, `timeline[]` of contract events with block time + tx hash) and agreement-level `timeline[]` |
| GET | `/api/v1/agreements/{agreement_id}/milestones/{milestone_id}` | One milestone, same shape |

### Spec endpoint 1: deliverable submission
`POST /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit` (contractor, milestone `DEPOSITED`)

* JSON (spec): `{submission_title, deliverable_description, ipfs_attachment_cid}`, where the CID comes from
  `/api/v1/ipfs/upload`.
* or multipart: `submission_title`, `deliverable_description` and either `file` (pinned here) or
  `ipfs_attachment_cid`.
* `201 {milestone_id, status: "SUBMITTED", ipfs_metadata_url: "ipfs://<cid>", submitted_at}`. Then the contractor
  calls `submitMilestone(agreementId, milestoneId, bytes32)` on-chain with the CID's digest
  (`frontend/src/lib/cid.ts`). The CID must be CIDv0 because the escrow stores only the 32-byte digest.
* If the milestone was funded seconds ago, the API waits up to `INDEXER_WAIT_SECONDS` for the indexer.

### Disputes
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/disputes?role=any|party|juror` | Caller's disputes |
| GET | `/api/v1/disputes/{dispute_id}` | State (`WAITING`, `COMMIT`, `REVEAL`, `APPEAL`, `RESOLVED`), `phase_deadline`, `current_round`, `winning_ruling`, `court_name`, `viewer_role`, milestone + deliverable CID, parties, `evidence_count`, `rounds[]`, `timeline[]` |
| GET | `/api/v1/disputes/{dispute_id}/rounds` | Per round: deadlines, `appealed`, votes committed/revealed, per-juror status; a juror's `vote_choice` only after reveal |
| GET | `/api/v1/disputes/{dispute_id}/evidence` | Oldest first, with `submitter_role` |

### Spec endpoint 2: evidence submission
`POST /api/v1/disputes/{dispute_id}/evidence` (client or contractor; `409` once RESOLVED)

* Body: `{evidence_title, evidence_summary, file_cid}` (CIDv0 or base32 CIDv1).
* `200 {evidence_id, dispute_id, ipfs_evidence_url, timestamp, erc1497_evidence_url}`. The API also pins an
  ERC-1497 evidence document `{name, description, fileURI}`; its URI is the extra `erc1497_evidence_url` field.

### Spec endpoint 3: juror dashboard
`GET /api/v1/juror/{wallet_address}/disputes` (only for the signed-in wallet)

```json
{"wallet_address": "0x7099...", "active_drawn_disputes": [{"dispute_id": 42, "court_name": "General Court",
  "current_phase": "COMMIT", "commit_deadline": "...", "reveal_deadline": "...", "drawn_votes_count": 2,
  "dispute_uuid": "...", "round_index": 0, "phase_deadline": "...", "has_committed": false, "has_revealed": false,
  "agreement_id": "...", "milestone_index": 1, "amount_wei": "1000000000000000000", "arbitrator_address": "0x..."}],
 "past_disputes": []}
```
Spec fields first; the rest are additions for the juror page. Active means drawn in the current round of an
unresolved dispute, sorted by the nearest deadline.

### IPFS
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/ipfs/upload` (multipart `file`) | Pins via Pinata (or mock) and returns `{cid, ipfs_url, gateway_url, filename, content_type, size_bytes}` |
| GET | `/api/v1/ipfs/{cid}` | Public. Serves the local cache copy (`IPFS_CACHE_DIR`, the spec's fallback cache; also makes mock-mode links work), else `307` to `IPFS_GATEWAY_URL`. Active content (HTML, SVG, …) is served as a download with `CSP: sandbox` |

### Live notifications
`WS /api/v1/ws`. Connect, send `{"type": "auth", "token": "<JWT>"}` (or use `?token=`), and receive
`{"type": "ready"}` followed by `{"type": "chain_event", "event", "agreement_id", "milestone_id", "dispute_id",
"tx_hash", "block_number", "block_timestamp", "data", "participants"}` for events concerning the wallet (its
agreements, and disputes where it is a juror). The indexer publishes to Redis after each database commit.

## Marketplace (Pact)

Browsing is public; everything else needs the Bearer token. Full schemas: `http://localhost:8000/docs`.

| Area | Endpoints |
|---|---|
| Sign-in | `POST /auth/login` (username or email + password, throttled), `POST /auth/password`, `GET /auth/demo-accounts` (only with `DEMO_MODE=true`) |
| Site | `GET /config` (chain, contract and court addresses), `GET /categories`, `GET /courts` (with on-chain fees and timers), `GET /chain/status` (indexed block) |
| Profiles | `PATCH /users/me` (username, headline, bio, skills, languages, ...), `GET /profiles/{username or wallet}` (public) |
| Listings | `GET /services` (`q`, `category`, `subcategory`, `seller`, `max_price_wei`, `max_days`, `sort`), `GET /services/{id}`, `POST /services`, `PUT /services/{id}`, `DELETE /services/{id}`, `GET /services/mine`, `PUT/DELETE /services/{id}/favorite`, `GET /favorites` |
| Orders | `POST /orders` (client requests a listing), `POST /orders/offers` (contractor's custom offer), `GET /orders`, `GET /orders/{id}`, `POST /orders/{id}/accept`, `/decline`, `/cancel`, `POST /orders/{id}/milestones` (propose), `POST /orders/{id}/milestones/{mid}/accept`, `/decline`, `/withdraw`, `POST /orders/{id}/revision`, `POST /orders/{id}/reviews` |
| Messages | `GET /conversations`, `POST /conversations` (open a direct thread), `GET/POST /conversations/{id}/messages`, `POST /conversations/{id}/read` |
| Notifications | `GET /notifications`, `POST /notifications/read`, `GET /me/summary` (badge counts), `GET /dashboard` |

All paths are under `/api/v1`. Money never moves through the API: the client's wallet calls
`MilestoneEscrow.openOrder` / `fundMilestone`, and the indexer mirrors the result into these responses
(see [architecture.md](architecture.md)). `WS /api/v1/ws` pushes `chain_event`, `notification`, `message` and
`order_update` messages to the wallets they concern.

## Running

```bash
docker compose up --build db redis anvil backend indexer keeper   # schema.sql changed: docker compose down -v first
cd backend && python -m app.db.init                               # non-Docker databases: apply schema.sql
```