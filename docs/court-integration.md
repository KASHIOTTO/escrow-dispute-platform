# Court ↔ backend integration contract

The backend (indexer, keepers, juror dashboard) reads the Arbitrator ("court") contract through the small surface
below. The court can be implemented any way it likes internally (staking, sortition, commit-reveal, appeals); it
only has to **emit these events and expose these functions** with exactly these signatures. Everything here is
encoded in `backend/app/chain/abi.py`; if the court must differ, change it there in the same PR.

A complete reference implementation used by the backend tests lives in
`backend/tests/chain/contracts/MockCourt.sol` (fixed juror pool, no tokens). It is a test double, not the court.

## 1. Phase enum

`uint8` values, used in `PhaseChanged.phase` and returned by `currentPhase`:

| Value | Name | Meaning | Ends when |
|---|---|---|---|
| 0 | `WAITING` | Dispute created (or appealed): evidence period, jurors not drawn yet | deadline → draw jurors, go to COMMIT |
| 1 | `COMMIT` | Drawn jurors submit `keccak256(abi.encodePacked(choice, salt))` | deadline → REVEAL |
| 2 | `REVEAL` | Jurors reveal `(choice, salt)` | deadline → tally, go to APPEAL |
| 3 | `APPEAL` | Ruling known; the loser may fund an appeal (new round) | deadline → RESOLVED, call `arbitrable.rule()` |
| 4 | `RESOLVED` | Final; `deadline` is 0 | — |

Rulings follow the escrow: `1` = client wins, `2` = contractor wins, `3` = split.

## 2. Events the backend indexes

```solidity
// Every phase change, including the initial WAITING phase emitted from createDispute().
event PhaseChanged(uint256 indexed disputeId, uint256 indexed round, uint8 phase, uint256 deadline);
// A round's jurors were drawn and its schedule fixed (round 0 = first round; J_r = J_0 * 2^r).
event RoundStarted(uint256 indexed disputeId, uint256 indexed round, uint256 jurorCount,
                   uint256 commitDeadline, uint256 revealDeadline);
// One event per juror per round; `votes` = seats drawn (multi-seat draws allowed).
event JurorDrawn(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 votes);
event VoteCommitted(uint256 indexed disputeId, uint256 indexed round, address indexed juror);
event VoteRevealed(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 choice);
event JurorSlashed(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 amount);
```

Rules the indexer relies on:

* Emit `PhaseChanged` **every** time the phase changes, with the deadline of the new phase (0 for RESOLVED).
* Emit a round's `JurorDrawn` events and its `RoundStarted` in the same transaction as the round's
  `PhaseChanged(..., COMMIT, ...)` (order within the transaction does not matter).
* Deadlines are Unix seconds compared with `block.timestamp`.
* `disputeId` is the value `createDispute` returned to the escrow (it appears in the escrow's `DisputeRaised`).
* Subcourts: the escrow's `arbitratorExtraData` starts with a 32-byte word holding the subcourt id
  (`abi.encode(subcourtId, ...)`, Kleros style). Empty extra data = subcourt 0. Names come from `COURT_NAMES`.

## 3. Functions the keepers call (spec: BullMQ task table)

```solidity
// View used to verify a job is still needed (and to schedule after restarts).
function currentPhase(uint256 disputeId) external view returns (uint8 phase, uint256 round, uint256 deadline);
// Anyone may call once block.timestamp >= deadline of the current phase. Reverts otherwise.
function executePhaseTransition(uint256 disputeId) external;
// After the current round's reveal deadline: slash every drawn juror who did not reveal.
// Must revert (e.g. "Nothing to slash") when there is nobody left to slash, so the keeper can tell.
function slashUnrevealedJurors(uint256 disputeId) external;
```

They must be **permissionless** (no `onlyOwner`): the keeper uses its own key, `KEEPER_PRIVATE_KEY`.

## 4. Escrow hook (not yet in `MilestoneEscrow.sol`)

The spec's third keeper task targets the escrow:

```solidity
// Anyone may call. Settles every milestone of the agreement whose deadline passed without action.
function executeDefaultSettlement(uint256 agreementId) external;
```

The keeper calls it after each milestone deadline if the milestone is still `Deposited` or `Submitted`, after a
dry run (`eth_call`) shows it would not revert. **Until the function exists the keeper reports these jobs as
`unsupported` and sends nothing.** Reference behaviour (in `backend/tests/chain/contracts/KeeperTestEscrow.sol`):
refund every milestone still `Deposited` after its deadline, emit `MilestoneRefunded`, revert with
`"Nothing to settle"` if nothing was due. What to do with an unreviewed `Submitted` milestone is a contract decision.

## 5. Wiring checklist

1. Deploy the court; set `ARBITRATOR_CONTRACT_ADDRESS` (comma-separated if several) for the **indexer** and the
   **keeper**. Only listed courts are indexed or called; a dispute naming any other arbitrator is ignored.
2. Set `VITE_ARBITRATOR_ADDRESS` so the frontend pre-fills it in `createAgreement`.
3. Fund the keeper account with a little ETH for gas (on Anvil, account #9 already has 10,000 ETH).
4. Run `forge test` for the court, then `cd backend && pytest tests/chain` against the real court by swapping
   `MockCourt` for it in `tests/chain/test_keepers.py` (the test only uses the functions above, `setJurorPool`
   aside).