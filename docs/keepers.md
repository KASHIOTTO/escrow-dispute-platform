# Keepers (BullMQ deadline automation)

Contracts cannot act on their own when a deadline passes, so the keepers do it (spec: *Off-Chain Asynchronous
State Engine Workflow* and *Off-Chain Automation Worker Tasks*). The service uses the official Python port of
BullMQ (`bullmq` on PyPI) on Redis 7. Its queues are wire-compatible with Node BullMQ, so BullMQ dashboards can
inspect them.

```
 contract events ──► scheduler ──(delayed job, fires at deadline + grace)──► Redis/BullMQ ──► worker ──► tx
 (MilestoneFunded,    app/keepers/scheduler.py                                         app/keepers/processor.py
  PhaseChanged)
```

## Jobs

| Job (`job.name`) | Scheduled from | Fires at | Worker checks before acting | Transaction |
|---|---|---|---|---|
| `dispute.phase_transition` | `PhaseChanged` with a timed phase (WAITING, COMMIT, REVEAL, APPEAL) | phase deadline | `currentPhase()` still equals the job's (phase, round), and the chain clock is past the deadline | `Arbitrator.executePhaseTransition(disputeId)` |
| `dispute.slash_unrevealed` | `PhaseChanged(..., REVEAL, deadline)` | reveal deadline | dry run (`eth_call`) succeeds, i.e. someone is left to slash | `Arbitrator.slashUnrevealedJurors(disputeId)` |
| `milestone.default_settlement` | `MilestoneFunded(..., deadline)` | milestone deadline | milestone still DEPOSITED/SUBMITTED; escrow exposes the function; dry run succeeds | `MilestoneEscrow.executeDefaultSettlement(agreementId)` |

Each job completes with a result such as `{"status": "executed", "tx_hash", "block_number", "gas_used",
"seconds_after_deadline"}`. Other statuses: `stale` (someone else already advanced it), `already_resolved`,
`nothing_to_slash`, `not_settleable` (the contract declined, with its revert reason), and `unsupported` (the
contract lacks the function; nothing is sent).

## Correctness and reliability

* **Idempotent:** job ids are deterministic (`<name>-<chain>-<contract>-<id>-<round>-<phase>-<deadline>`), so
  re-scanning blocks never duplicates a job. Completed jobs are kept 7 days so ids stay reserved. Every handler
  re-reads the chain before acting.
* **Chain time, not host time:** a job that fires early (clock skew, or Anvil's clock running ahead after a burst
  of blocks) checks the pending block's timestamp and goes back to sleep (`moveToDelayed`). It is not counted as a
  failed attempt. Simulations and gas estimates use the `pending` block: on an idle Anvil node `latest` can be
  minutes old and would falsely revert deadline checks.
* **Retries:** RPC errors and reverted transactions are retried up to `KEEPER_MAX_ATTEMPTS` times (default 10)
  with exponential backoff from `KEEPER_BACKOFF_MS` (2 s → about 34 min in total). Jobs that still fail stay in
  the failed set for 30 days.
* **Restarts:** the scheduler's block cursor and every job live in Redis. A restart resumes; nothing is lost.
* **One signer:** the worker runs with concurrency 1 and a nonce lock. Run one worker per `KEEPER_PRIVATE_KEY`.
* **Spec metric:** "100% of expired phase transitions within 120 seconds". The tests assert every executed job's
  `seconds_after_deadline` is below 120. Locally it is about 1–3 s (grace + one block).

## Operating

```bash
python -m app.keepers                    # scheduler + worker in one process (docker compose service `keeper`)
python -m app.keepers --role scheduler   # or split them across processes/hosts
python -m app.keepers --role worker
python -m app.keepers --rescan           # re-schedule from KEEPER_START_BLOCK (e.g. after flushing Redis)
python -m app.keepers --rescan 1234567   # ... or from a given block
python -m app.keepers status             # {"waiting", "active", "delayed", "completed", "failed"} counts
docker compose logs -f keeper
```

Configuration (`.env.example`): `RPC_URL`, `ESCROW_CONTRACT_ADDRESS`, `ARBITRATOR_CONTRACT_ADDRESS` (trusted
courts only), `REDIS_URL`, `KEEPER_PRIVATE_KEY` (Anvil #9 locally; a dedicated funded key on Arbitrum),
`KEEPER_QUEUE_NAME`, `KEEPER_GRACE_SECONDS`, `KEEPER_POLL_INTERVAL_SECONDS`, `KEEPER_START_BLOCK`,
`KEEPER_CONFIRMATIONS`, `KEEPER_MAX_ATTEMPTS`, `KEEPER_BACKOFF_MS`, `KEEPER_TX_TIMEOUT_SECONDS`.

## Dependencies on contract work

* The court must expose the functions and events in [court-integration.md](court-integration.md). Until
  `ARBITRATOR_CONTRACT_ADDRESS` is set, only milestone jobs are scheduled.
* `MilestoneEscrow.executeDefaultSettlement` does not exist yet. Those jobs finish as `unsupported` (no
  transaction) until it does; see the reference behaviour in court-integration.md.
* `slashUnrevealedJurors(disputeId)` (spec signature) slashes the court's *current* round. If a keeper is down
  through a whole appeal window and a new round starts, the previous round's non-revealers must be slashed by the
  court's own logic.