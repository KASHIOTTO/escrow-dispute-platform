# Keepers (BullMQ deadline automation)

Contracts cannot act on their own when a deadline passes, so the keepers do it (spec: *Off-Chain Asynchronous
State Engine Workflow* and *Off-Chain Automation Worker Tasks*). The service uses the official Python port of
BullMQ (`bullmq` on PyPI) on Redis 7. Its queues are wire-compatible with Node BullMQ, so BullMQ dashboards can
inspect them.

```
 contract events ──► scheduler ──(delayed job, fires at deadline + grace)──► Redis/BullMQ ──► worker ──► tx
 (MilestoneFunded,    app/keepers/scheduler.py                                         app/keepers/processor.py
  MilestoneSubmitted, JurorsDrawn, ...)
```

## Jobs

| Job (`job.name`) | Scheduled from | Fires at | Worker checks before acting | Transaction |
|---|---|---|---|---|
| `milestone.default_settlement` | `MilestoneFunded`, `MilestoneDeadlineExtended` | delivery deadline | milestone still DEPOSITED/SUBMITTED and `settlementTime()` is not later than the job's deadline (else `superseded`) | `MilestoneEscrow.executeDefaultSettlement(agreementId)`: refunds the client |
| `milestone.default_settlement` | `MilestoneSubmitted` | `settlementTime()` = delivery + review period | same | same call: releases the payment to the contractor |
| `dispute.phase_transition` | `JurorsDrawn` (once per round) | commit deadline, and again at the reveal deadline | dispute open, still in the job's round, dry run succeeds | `JurorCourt.executePhaseTransition(disputeId)`: announces REVEAL, then APPEAL (which also slashes jurors who did not reveal) |
| `dispute.execute_ruling` | `JurorsDrawn` (once per round) | end of the round's appeal window | dispute open, still in the job's round (not appealed) | `JurorCourt.executeRuling(disputeId)`: final ruling, juror rewards, escrow payout |
| `dispute.slash_unrevealed` | not scheduled (the APPEAL announcement slashes); kept for manual use | reveal deadline | dry run succeeds | `JurorCourt.slashUnrevealedJurors(disputeId)` |

JurorCourt derives its phase from the clock, so nothing is ever blocked waiting for a keeper: the phase
announcements exist for the indexer, the UI and the slashing they trigger, and anyone may call `executeRuling`
(the dispute page has a button for it) if the keeper is down.

Each job completes with a result such as `{"status": "executed", "tx_hash", "block_number", "gas_used",
"seconds_after_deadline"}`. Other statuses: `stale` (someone else already did it, or the round was appealed),
`superseded` (the milestone was delivered or its deadline extended: a later job owns it), `already_resolved`,
`nothing_to_slash` and `not_settleable` (the contract declined, with its revert reason).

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

Configuration (`.env.example`): `RPC_URL`, `ESCROW_CONTRACT_ADDRESS`, `COURT_ADDRESSES` (trusted courts; defaults
to the five courts in `backend/app/marketplace/courts.py`), `REDIS_URL`, `KEEPER_PRIVATE_KEY` and the
`KEEPER_*` tunables. The keeper account pays the gas: Anvil account #9 locally, a dedicated funded key elsewhere.

## Tests

`backend/tests/chain/test_keepers.py` runs the scheduler and a BullMQ worker against Anvil and the real contracts:
refund at the deadline, release after the review period, extended deadlines, a full dispute (announcements,
slashing, ruling), rescans, untrusted courts and the CLI.
