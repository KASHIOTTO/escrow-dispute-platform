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
    )
}

ESCROW_FUNCTIONS: list[dict[str, Any]] = [
    _function("agreements", [("", "uint256")],
              [("client", "address"), ("contractor", "address"), ("arbitrator", "address"),
               ("arbitratorExtraData", "bytes"), ("milestoneCount", "uint256")], "view"),
    _function("getMilestone", [("_agreementId", "uint256"), ("_milestoneId", "uint256")],
              [("amount", "uint256"), ("deadline", "uint256"), ("state", "uint8"),
               ("submissionIpfsHash", "bytes32"), ("disputeId", "uint256")], "view"),
    # Keeper target (spec: Default Settlement Trigger). Not yet in MilestoneEscrow.sol: see docs/court-integration.md.
    _function("executeDefaultSettlement", [("agreementId", "uint256")]),
]

ESCROW_ABI: list[dict[str, Any]] = [*ESCROW_EVENTS.values(), *ESCROW_FUNCTIONS]

# MilestoneEscrow.MilestoneState, indexed by the uint8 the contract returns.
ESCROW_MILESTONE_STATES = ("INITIALIZED", "DEPOSITED", "SUBMITTED", "APPROVED", "DISPUTED", "RESOLVED", "REFUNDED")

# ------------------------------------------------------------------------------------------------- court
COURT_EVENTS: dict[str, dict[str, Any]] = {
    e["name"]: e
    for e in (
        # Every timed phase change (also the initial WAITING phase when the dispute is created).
        _event("PhaseChanged", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("phase", "uint8", False), ("deadline", "uint256", False)),
        # Jurors for `round` were drawn and its commit/reveal schedule is fixed.
        _event("RoundStarted", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("jurorCount", "uint256", False), ("commitDeadline", "uint256", False),
               ("revealDeadline", "uint256", False)),
        _event("JurorDrawn", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("juror", "address", True), ("votes", "uint256", False)),
        _event("VoteCommitted", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("juror", "address", True)),
        _event("VoteRevealed", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("juror", "address", True), ("choice", "uint256", False)),
        _event("JurorSlashed", ("disputeId", "uint256", True), ("round", "uint256", True),
               ("juror", "address", True), ("amount", "uint256", False)),
    )
}

COURT_FUNCTIONS: list[dict[str, Any]] = [
    _function("currentPhase", [("disputeId", "uint256")],
              [("phase", "uint8"), ("round", "uint256"), ("deadline", "uint256")], "view"),
    _function("executePhaseTransition", [("disputeId", "uint256")]),
    _function("slashUnrevealedJurors", [("disputeId", "uint256")]),
]

COURT_ABI: list[dict[str, Any]] = [*COURT_EVENTS.values(), *COURT_FUNCTIONS]

# Court phase enum, indexed by the uint8 emitted in PhaseChanged / returned by currentPhase.
COURT_PHASES = ("WAITING", "COMMIT", "REVEAL", "APPEAL", "RESOLVED")
TIMED_PHASES = frozenset({"WAITING", "COMMIT", "REVEAL", "APPEAL"})


def phase_name(value: int) -> str:
    return COURT_PHASES[value] if 0 <= value < len(COURT_PHASES) else f"UNKNOWN_{value}"


ALL_EVENTS: dict[str, dict[str, Any]] = {**ESCROW_EVENTS, **COURT_EVENTS}
TOPIC_TO_EVENT: dict[str, str] = {topic0(entry): name for name, entry in ALL_EVENTS.items()}