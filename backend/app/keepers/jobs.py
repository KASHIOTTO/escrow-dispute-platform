"""Keeper job types. Job ids are deterministic, so re-scanning old blocks never schedules a job twice."""
from __future__ import annotations
import re
from typing import Any

PHASE_TRANSITION = "dispute.phase_transition"    # JurorCourt.executePhaseTransition(disputeId)
SLASH_UNREVEALED = "dispute.slash_unrevealed"    # JurorCourt.slashUnrevealedJurors(disputeId)
EXECUTE_RULING = "dispute.execute_ruling"        # JurorCourt.executeRuling(disputeId)
DEFAULT_SETTLEMENT = "milestone.default_settlement"  # MilestoneEscrow.executeDefaultSettlement(agreementId)

JOB_NAMES = (PHASE_TRANSITION, SLASH_UNREVEALED, EXECUTE_RULING, DEFAULT_SETTLEMENT)
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")


def job_id(name: str, *parts: Any) -> str:
    # BullMQ keys are ':'-separated, so custom ids must not contain ':'.
    return _UNSAFE.sub("_", "-".join([name, *(str(p).lower() for p in parts)]))


def phase_transition(chain_id: int, court: str, dispute_id: int, round_: int, phase: str,
                     deadline: int) -> tuple[str, dict[str, Any], str]:
    """`phase` is the phase that ENDS at `deadline` (COMMIT or REVEAL); the job announces the next one."""
    data = {"chain_id": chain_id, "court": court, "dispute_id": dispute_id, "round": round_, "phase": phase,
            "deadline": deadline}
    return PHASE_TRANSITION, data, job_id(PHASE_TRANSITION, chain_id, court, dispute_id, round_, phase, deadline)


def slash_unrevealed(chain_id: int, court: str, dispute_id: int, round_: int,
                     deadline: int) -> tuple[str, dict[str, Any], str]:
    data = {"chain_id": chain_id, "court": court, "dispute_id": dispute_id, "round": round_, "deadline": deadline}
    return SLASH_UNREVEALED, data, job_id(SLASH_UNREVEALED, chain_id, court, dispute_id, round_, deadline)


def execute_ruling(chain_id: int, court: str, dispute_id: int, round_: int,
                   deadline: int) -> tuple[str, dict[str, Any], str]:
    """Fires when the appeal window of `round_` closes; a stale no-op if the round was appealed."""
    data = {"chain_id": chain_id, "court": court, "dispute_id": dispute_id, "round": round_, "deadline": deadline}
    return EXECUTE_RULING, data, job_id(EXECUTE_RULING, chain_id, court, dispute_id, round_, deadline)


def default_settlement(chain_id: int, escrow: str, agreement_id: int, milestone_id: int,
                       deadline: int) -> tuple[str, dict[str, Any], str]:
    data = {"chain_id": chain_id, "escrow": escrow, "agreement_id": agreement_id, "milestone_id": milestone_id,
            "deadline": deadline}
    return DEFAULT_SETTLEMENT, data, job_id(DEFAULT_SETTLEMENT, chain_id, escrow, agreement_id, milestone_id, deadline)
