"""Minimal ABIs for the contracts the backend reads from and the keepers write to.

Escrow entries mirror contracts/src/MilestoneEscrow.sol. Court entries are the integration surface the backend
expects from the Arbitrator contract (documented in docs/court-integration.md); the keeper targets follow the spec's
BullMQ task table: Arbitrator.executePhaseTransition / slashUnrevealedJurors and
MilestoneEscrow.executeDefaultSettlement.
"""
from __future__ import annotations
from typing import Any
from web3 import Web3


def _event(name: str, *inputs: tuple[str, str, bool]) -> dict[str, Any]:
    return {
        "type": "event",
        "name": name,
        "anonymous": False,
        "inputs": [{"name": arg, "type": typ, "indexed": indexed} for arg, typ, indexed in inputs],
    }


def _function(name: str, inputs: list[tuple[str, str]], outputs: list[tuple[str, str]] | None = None,
              mutability: str = "nonpayable") -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "stateMutability": mutability,
        "inputs": [{"name": arg, "type": typ} for arg, typ in inputs],
        "outputs": [{"name": arg, "type": typ} for arg, typ in (outputs or [])],
    }


def event_signature(abi_entry: dict[str, Any]) -> str:
    return f"{abi_entry['name']}({','.join(i['type'] for i in abi_entry['inputs'])})"


def topic0(abi_entry: dict[str, Any]) -> str:
    return Web3.to_hex(Web3.keccak(text=event_signature(abi_entry))).lower()


# ------------------------------------------------------------------------------------------------ escrow
ESCROW_EVENTS: dict[str, dict[str, Any]] = {
    e["name"]: e
    for e in (
        _event("AgreementCreated", ("agreementId", "uint256", True), ("client", "address", True),
               ("contractor", "address", True), ("arbitrator", "address", False)),
        _event("MilestoneFunded", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("amount", "uint256", False), ("deadline", "uint256", False)),
        _event("MilestoneSubmitted", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("ipfsHash", "bytes32", False)),
        _event("MilestoneApproved", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("amount", "uint256", False)),
        _event("MilestoneRefunded", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("amount", "uint256", False)),
        _event("DisputeRaised", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("disputeId", "uint256", False)),
        _event("RulingExecuted", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("ruling", "uint256", False)),
        # Pact order flow
        _event("AgreementReference", ("agreementId", "uint256", True), ("orderRef", "bytes32", True)),
        _event("MilestoneDeadlineExtended", ("agreementId", "uint256", True), ("milestoneId", "uint256", True),
               ("deadline", "uint256", False)),
        # ERC-1497: evidence anchored by a party (the group id packs agreement and milestone)
        _event("Evidence", ("_arbitrator", "address", True), ("_evidenceGroupID", "uint256", True),
               ("_party", "address", True), ("_evidence", "string", False)),
    )
}

ESCROW_FUNCTIONS: list[dict[str, Any]] = [
    _function("agreements", [("", "uint256")],
              [("client", "address"), ("contractor", "address"), ("arbitrator", "address"),
               ("arbitratorExtraData", "bytes"), ("milestoneCount", "uint256")], "view"),
    _function("getMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256")],
              [("amount", "uint256"), ("deadline", "uint256"), ("state", "uint8"),
               ("submissionIpfsHash", "bytes32"), ("disputeId", "uint256")], "view"),
    _function("executeDefaultSettlement", [("agreementId", "uint256")]),
    _function("settlementTime", [("_agreementId", "uint256"), ("_milestoneId", "uint256")],
              [("", "uint256")], "view"),
    _function("getMilestoneTiming", [("_agreementId", "uint256"), ("_milestoneId", "uint256")],
              [("deadline", "uint256"), ("submittedAt", "uint256"), ("settleAt", "uint256")], "view"),
    _function("reviewPeriod", [], [("", "uint256")], "view"),
    _function("agreementCount", [], [("", "uint256")], "view"),
    _function("pendingWithdrawals", [("", "address")], [("", "uint256")], "view"),
    # Writes used by the seeder and the live-chain tests (the browser signs these for real users).
    _function("createAgreement", [("_contractor", "address"), ("_arbitrator", "address"), ("_extraData", "bytes")],
              [("", "uint256")]),
    _function("openOrder", [("_contractor", "address"), ("_arbitrator", "address"), ("_extraData", "bytes"),
                            ("_orderRef", "bytes32"), ("_metaEvidence", "string"), ("_deadline", "uint256")],
              [("agreementId", "uint256")], "payable"),
    _function("fundMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256"), ("_deadline", "uint256")],
              mutability="payable"),
    _function("extendDeadline", [("_agreementId", "uint256"), ("_milestoneId", "uint256"),
                                 ("_newDeadline", "uint256")]),
    _function("submitMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256"),
                                  ("_ipfsHash", "bytes32")]),
    _function("approveMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256")]),
    _function("refundMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256")]),
    _function("raiseDispute", [("_agreementId", "uint256"), ("_milestoneId", "uint256")], mutability="payable"),
    _function("submitEvidence", [("_agreementId", "uint256"), ("_milestoneId", "uint256"),
                                 ("_evidence", "string")]),
    _function("withdrawPending", []),
]

ESCROW_ABI: list[dict[str, Any]] = [*ESCROW_EVENTS.values(), *ESCROW_FUNCTIONS]
ESCROW_MILESTONE_STATES = ("INITIALIZED", "DEPOSITED", "SUBMITTED", "APPROVED", "DISPUTED", "RESOLVED", "REFUNDED")

# ------------------------------------------------------------------------------------------------- court
ALL_COURT_EVENTS: tuple[dict[str, Any], ...] = (
    # Legacy interface events
    _event("PhaseChanged", ("disputeId", "uint256", True), ("round", "uint256", True),
           ("phase", "uint8", False), ("deadline", "uint256", False)),
    _event("RoundStarted", ("disputeId", "uint256", True), ("round", "uint256", True),
           ("jurorCount", "uint256", False), ("commitDeadline", "uint256", False),
           ("revealDeadline", "uint256", False)),
    _event("JurorDrawn", ("disputeId", "uint256", True), ("round", "uint256", True),
           ("juror", "address", True), ("votes", "uint256", False)),
    _event("JurorSlashed", ("disputeId", "uint256", True), ("round", "uint256", True),
           ("juror", "address", True), ("amount", "uint256", False)),
    _event("VoteCommitted", ("disputeId", "uint256", True), ("juror", "address", True),
           ("commitHash", "bytes32", False)),
    # MockCourt.sol legacy VoteCommitted signature
    _event("VoteCommitted", ("disputeId", "uint256", True), ("round", "uint256", True),
           ("juror", "address", True)),

    # Multi-tier JurorCourt events
    _event("DisputeCreated", ("disputeID", "uint256", True), ("arbitrable", "address", True), ("fee", "uint256", False)),
    _event("JurorsDrawn", ("disputeID", "uint256", True), ("roundIndex", "uint256", True),
           ("drawnJurors", "address[]", False), ("commitDeadline", "uint256", False), ("revealDeadline", "uint256", False)),
    _event("VoteCommitted", ("disputeID", "uint256", True), ("roundIndex", "uint256", True),
           ("juror", "address", True), ("commitHash", "bytes32", False)),
    _event("VoteRevealed", ("disputeID", "uint256", True), ("roundIndex", "uint256", True),
           ("juror", "address", True), ("ruling", "uint256", False)),
    _event("DisputeAppealed", ("disputeID", "uint256", True), ("newRoundIndex", "uint256", True),
           ("appealFee", "uint256", False)),
    _event("RulingFinalized", ("disputeID", "uint256", True), ("winningRuling", "uint256", False),
           ("tied", "bool", False)),
)

COURT_EVENTS: dict[str, dict[str, Any]] = {e["name"]: e for e in ALL_COURT_EVENTS}

COURT_FUNCTIONS: list[dict[str, Any]] = [
    _function("currentPhase", [("disputeId", "uint256")],
              [("phase", "uint8"), ("round", "uint256"), ("deadline", "uint256")], "view"),
    _function("executePhaseTransition", [("disputeId", "uint256")]),
    _function("slashUnrevealedJurors", [("disputeId", "uint256")]),

    _function("getDispute", [("disputeID", "uint256")],
              [("arbitrable", "address"), ("choices", "uint256"), ("currentRound", "uint256"),
               ("finalRuling", "uint256"), ("closed", "bool")], "view"),
    _function("getRound", [("disputeID", "uint256"), ("roundIndex", "uint256")],
              [("jurorCount", "uint256"), ("fee", "uint256"), ("commitDeadline", "uint256"),
               ("revealDeadline", "uint256"), ("appealDeadline", "uint256"), ("phase", "uint8"),
               ("tentativeRuling", "uint256"), ("drawnJurors", "address[]")], "view"),
    _function("executeRuling", [("disputeID", "uint256")]),
    _function("appeal", [("disputeID", "uint256"), ("extraData", "bytes")], mutability="payable"),
    _function("arbitrationCost", [("extraData", "bytes")], [("", "uint256")], "view"),
    _function("getAppealCost", [("disputeID", "uint256")], [("", "uint256")], "view"),
    _function("baseArbitrationFee", [], [("", "uint256")], "view"),
    _function("commitDuration", [], [("", "uint256")], "view"),
    _function("revealDuration", [], [("", "uint256")], "view"),
    _function("appealDuration", [], [("", "uint256")], "view"),
    _function("jurorPoolSize", [], [("", "uint256")], "view"),
    _function("disputeCount", [], [("", "uint256")], "view"),
    _function("MIN_STAKE", [], [("", "uint256")], "view"),
    _function("stakedBalance", [("", "address")], [("", "uint256")], "view"),
    _function("ethRewards", [("", "address")], [("", "uint256")], "view"),
    _function("activeDisputeCount", [("", "address")], [("", "uint256")], "view"),
    _function("hashVote", [("disputeID", "uint256"), ("roundIndex", "uint256"), ("juror", "address"),
                           ("ruling", "uint256"), ("salt", "bytes32")], [("", "bytes32")], "pure"),
    _function("stake", [("amount", "uint256")]),
    _function("unstake", [("amount", "uint256")]),
    _function("commitVote", [("disputeID", "uint256"), ("commitHash", "bytes32")]),
    _function("revealVote", [("disputeID", "uint256"), ("ruling", "uint256"), ("salt", "bytes32")]),
    _function("withdrawEthRewards", []),
]

JURY_TOKEN_ABI: list[dict[str, Any]] = [
    _function("balanceOf", [("account", "address")], [("", "uint256")], "view"),
    _function("allowance", [("owner", "address"), ("spender", "address")], [("", "uint256")], "view"),
    _function("faucetClaimed", [("", "address")], [("", "bool")], "view"),
    _function("approve", [("spender", "address"), ("amount", "uint256")], [("", "bool")]),
    _function("transfer", [("to", "address"), ("amount", "uint256")], [("", "bool")]),
    _function("mint", [("to", "address"), ("amount", "uint256")]),
    _function("faucet", []),
]

COURT_ABI: list[dict[str, Any]] = [*ALL_COURT_EVENTS, *COURT_FUNCTIONS]

COURT_PHASES = ("WAITING", "COMMIT", "REVEAL", "APPEAL", "RESOLVED")
TIMED_PHASES = frozenset({"WAITING", "COMMIT", "REVEAL", "APPEAL"})


def phase_name(value: int) -> str:
    return COURT_PHASES[value] if 0 <= value < len(COURT_PHASES) else f"UNKNOWN_{value}"


ALL_EVENTS_LIST: list[dict[str, Any]] = [*ESCROW_EVENTS.values(), *ALL_COURT_EVENTS]
ALL_EVENTS: dict[str, dict[str, Any]] = {e["name"]: e for e in ALL_EVENTS_LIST}
TOPIC_TO_ABI: dict[str, dict[str, Any]] = {topic0(e): e for e in ALL_EVENTS_LIST}
TOPIC_TO_EVENT: dict[str, str] = {topic0(entry): entry["name"] for entry in ALL_EVENTS_LIST}