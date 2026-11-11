# Pact architecture

Pact is a freelance marketplace where every milestone is held by an escrow contract and disputes are decided by
staked jurors. Off-chain services handle discovery, negotiation and chat; the chain holds the money and the rulings.

```
 React (frontend/)  ──HTTP/WS──►  FastAPI (backend/app/api)  ──►  PostgreSQL
        │                               ▲      ▲
        │ wallet transactions           │      └── Redis: pub/sub for live pushes, BullMQ queue, sessions
        ▼                               │
 Anvil / EVM chain ──events──► indexer (app/indexer) ──► orders, chat system messages, notifications
   MilestoneEscrow                      ▲
   JuryToken + 5 JurorCourts  ◄──tx── keepers (app/keepers): deadlines → refunds, releases, rulings
```

## Life of an order

| Step | Where | What happens |
|---|---|---|
| Request or offer | API | A client orders a listing (`REQUESTED`) or a contractor sends a custom offer (`OFFERED`), each with one or more milestones (title, amount, delivery days). |
| Accept | API | The other side accepts (`ACCEPTED`). The terms are pinned as ERC-1497 meta-evidence: this is what jurors would later be shown. |
| Fund milestone 1 | chain | The client calls `openOrder(contractor, court, "", orderRef, metaEvidenceURI, deadline)` with the amount. `orderRef` is the order's UUID; the indexer sees `AgreementReference`, checks that client, contractor and court match the order, and links them (`ACTIVE`). |
| More milestones | API then chain | Either side proposes a milestone, the other agrees, the client funds it with `fundMilestone(agreementId, position, deadline)`. All milestones live under the same on-chain agreement. |
| Deliver | API then chain | The contractor uploads the file (IPFS), then `submitMilestone` records its hash. A revised delivery may replace it while the client has not approved. |
| Approve / settle | chain | The client approves (`approveMilestone`), or does nothing and the keeper releases the payment after the review period. An undelivered milestone is refunded at its deadline. |
| Dispute | chain | Either party calls `raiseDispute` (paying the court's fee). See below. |
| Complete | indexer | When every funded milestone is settled and nothing is waiting, the order becomes `COMPLETED` (or `CANCELLED` if everything was refunded) and both sides can review each other. |

A milestone has two layers: the negotiation status in `order_milestones` (`PROPOSED`, `AGREED`, `DECLINED`,
`WITHDRAWN`) and, once funded, the escrow state mirrored in `milestones` (`DEPOSITED`, `SUBMITTED`, `APPROVED`,
`REFUNDED`, `DISPUTED`, `RESOLVED`). The API reports the escrow state when there is one.

## Courts and disputes

A listing's category selects one of five `JurorCourt` deployments (`backend/app/marketplace/courts.py`): design,
software and data, video and audio, writing and marketing, business and finance. Jurors stake JURY separately in
each court they want to serve, so a logo dispute is judged by people who chose the design court.

1. `raiseDispute` locks the milestone and the court draws 3 jurors, weighted by stake.
2. Jurors commit a hidden vote (`commitVote`), then reveal it (`revealVote`). Rulings: 1 refund the client,
   2 pay the contractor, 3 split.
3. During the appeal window either party may `appeal` (fee doubles each round; juries of 3, 7, 15, 31; at most
   four rounds).
4. `executeRuling` pays jurors who voted with the majority (fees plus stake slashed from the others), and calls
   `MilestoneEscrow.rule`, which pays out the milestone.

Parties upload evidence through the API (pinned to IPFS as ERC-1497 evidence JSON) and anchor it with
`MilestoneEscrow.submitEvidence`, which emits the standard `Evidence` event.

The phase shown in the UI (`COMMIT`, `REVEAL`, `APPEAL`, `EXECUTION`, `RESOLVED`) is computed from the round's
deadlines, one second conservatively, because the contract's phases follow block timestamps.

## Contract changes for the final milestone

`MilestoneEscrow`: `openOrder` (create + reference + meta-evidence + fund in one transaction), milestone ids
1..100, `extendDeadline`, re-delivery while `SUBMITTED`, either party may dispute, `submitEvidence`,
`settlementTime` / `executeDefaultSettlement` (refund when overdue, release after the review period), disputes
keyed by (arbitrator, disputeId) so several courts can share one escrow, and pull-payment fallback when a
recipient rejects ETH. `JuryToken`: a once-per-address `faucet()` for test networks. `JurorCourt`:
`jurorPoolSize()`. `Deploy.s.sol` deploys the escrow, the token and five courts at deterministic addresses.

## Persistence

`docker compose down` keeps four volumes that must stay together: PostgreSQL, the Anvil state file
(`anvil --state`, written every 15 s and on shutdown), Redis (append-only file: delayed keeper jobs) and the
uploaded-file cache. The schema (`backend/app/db/schema.sql`) is idempotent and applied on every start by the
`migrate` service; the indexer's block cursor is stored in PostgreSQL next to the data it describes.

## Demo data

`python -m app.seed` (compose service `seed`, `DEMO_MODE=true`) creates 29 fictional accounts on Anvil's public
development wallets, 23 listings, 20 completed orders with reviews, and five orders in different states. The
history is real on the local chain: each completed order was funded, delivered and approved through the escrow,
and the 15 jurors staked in every court. Demo sign-in and the seed refuse to run on any chain but 31337.
