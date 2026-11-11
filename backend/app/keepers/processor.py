"""Keeper job processor: verify the on-chain state when a deadline job fires, then advance it if still needed.

Every handler is idempotent. A job that fires after someone else already advanced the state completes as "stale";
a job that fires early (clock skew) is put back to sleep until the deadline; RPC errors and reverted transactions are
retried by BullMQ with exponential backoff.
"""
from __future__ import annotations
import logging
import time
from typing import Any, Callable
from bullmq import Job
from bullmq.custom_errors import DelayedError, UnrecoverableError
from web3 import AsyncWeb3
from web3.exceptions import ContractLogicError
from app.chain.abi import COURT_ABI, ESCROW_ABI, ESCROW_MILESTONE_STATES, phase_name
from app.keepers import jobs
from app.keepers.tx import TxSender, revert_reason, reverted_without_data

logger = logging.getLogger("escrow.keepers")

SLASH_SELECTOR = AsyncWeb3.keccak(text="slashUnrevealedJurors(uint256)")[:4]


class KeeperProcessor:
    def __init__(self, w3: AsyncWeb3, sender: TxSender, *, grace_seconds: float = 2.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.w3 = w3
        self.sender = sender
        self.grace_seconds = grace_seconds
        self.clock = clock
        self.handlers = {
            jobs.PHASE_TRANSITION: self.phase_transition,
            jobs.SLASH_UNREVEALED: self.slash_unrevealed,
            jobs.EXECUTE_RULING: self.execute_ruling,
            jobs.DEFAULT_SETTLEMENT: self.default_settlement,
        }

    async def __call__(self, job: Job, token: str) -> dict[str, Any]:
        handler = self.handlers.get(job.name)
        if handler is None:
            raise UnrecoverableError(f"unknown keeper job {job.name!r}")
        result = await handler(job, token, job.data)
        # Measured on the chain's clock: that is the clock the deadline is defined on.
        lag = await self.chain_time() - int(job.data.get("deadline", 0))
        logger.info("%s %s -> %s (%ss after deadline)", job.name, job.id, result.get("status"), lag)
        return {**result, "seconds_after_deadline": lag}

    async def chain_time(self) -> int:
        """block.timestamp the next transaction will see (the pending block; Anvil mines it at wall-clock time)."""
        try:
            return int((await self.w3.eth.get_block("pending"))["timestamp"])
        except Exception:  # RPCs without "pending" support
            return int((await self.w3.eth.get_block("latest"))["timestamp"])

    async def _wait_for_deadline(self, job: Job, token: str, deadline: int) -> None:
        """Re-delay the job unless the chain's clock is strictly past `deadline`.

        Contracts compare whole-second block timestamps (often with `>`), so a job that fires a fraction of a second
        after the deadline, or on a host whose clock runs ahead of the chain's, must wait for the chain.
        """
        chain_now = await self.chain_time()
        if chain_now > deadline:
            return
        wait_seconds = deadline + 1 - chain_now + self.grace_seconds
        await job.moveToDelayed(int((self.clock() + wait_seconds) * 1000), token)
        raise DelayedError()

    def _court(self, address: str):
        return self.w3.eth.contract(address=AsyncWeb3.to_checksum_address(address), abi=COURT_ABI)

    def _escrow(self, address: str):
        return self.w3.eth.contract(address=AsyncWeb3.to_checksum_address(address), abi=ESCROW_ABI)

    # ------------------------------------------------------------------------------------- dispute phases
    async def phase_transition(self, job: Job, token: str, data: dict[str, Any]) -> dict[str, Any]:
        """Announce the phase that starts at `deadline`. JurorCourt derives phases from the clock, so this does not
        gate anything; it emits PhaseChanged (which the indexer and the UI follow) and, when the reveal phase ends,
        slashes the jurors who did not reveal."""
        court = self._court(data["court"])
        dispute_id = int(data["dispute_id"])
        phase_value, round_now, _deadline = await court.functions.currentPhase(dispute_id).call()
        if phase_name(phase_value) == "RESOLVED":
            return {"status": "already_resolved"}
        if int(round_now) != int(data["round"]):
            return {"status": "stale", "current_round": int(round_now)}  # appealed: the new round has its own jobs
        await self._wait_for_deadline(job, token, int(data["deadline"]))
        fn = court.functions.executePhaseTransition(dispute_id)
        try:
            await self.sender.simulate(fn)
        except ContractLogicError as error:
            reason = revert_reason(error)
            if "No phase change" in reason or "already closed" in reason:
                return {"status": "stale", "reason": reason}  # someone else announced it first
            raise RuntimeError(f"executePhaseTransition reverted: {reason}") from error  # retry
        sent = await self.sender.send(fn)
        return {"status": "executed", "ended_phase": data["phase"], "round": int(round_now), **sent.as_dict()}

    async def execute_ruling(self, job: Job, token: str, data: dict[str, Any]) -> dict[str, Any]:
        """Deliver the final ruling once the last round's appeal window has closed."""
        court = self._court(data["court"])
        dispute_id = int(data["dispute_id"])
        _arbitrable, _choices, round_now, _ruling, closed = await court.functions.getDispute(dispute_id).call()
        if closed:
            return {"status": "already_resolved"}
        if int(round_now) != int(data["round"]):
            return {"status": "stale", "current_round": int(round_now)}  # appealed during the window
        await self._wait_for_deadline(job, token, int(data["deadline"]))
        fn = court.functions.executeRuling(dispute_id)
        try:
            await self.sender.simulate(fn)
        except ContractLogicError as error:
            reason = revert_reason(error)
            if "already closed" in reason:
                return {"status": "already_resolved"}
            raise RuntimeError(f"executeRuling reverted: {reason}") from error  # retry with backoff
        sent = await self.sender.send(fn)
        return {"status": "executed", "round": int(round_now), **sent.as_dict()}

    async def slash_unrevealed(self, job: Job, token: str, data: dict[str, Any]) -> dict[str, Any]:
        await self._wait_for_deadline(job, token, int(data["deadline"]))
        court = self._court(data["court"])
        fn = court.functions.slashUnrevealedJurors(int(data["dispute_id"]))
        try:
            await self.sender.simulate(fn)
        except ContractLogicError as error:
            if reverted_without_data(error) and not await self.sender.has_function(data["court"], SLASH_SELECTOR):
                logger.warning("Court %s has no slashUnrevealedJurors(uint256); skipping", data["court"])
                return {"status": "unsupported"}
            return {"status": "nothing_to_slash", "reason": revert_reason(error)}
        sent = await self.sender.send(fn)
        return {"status": "executed", **sent.as_dict()}

    # --------------------------------------------------------------------------------- milestone deadlines
    async def default_settlement(self, job: Job, token: str, data: dict[str, Any]) -> dict[str, Any]:
        """Refund an undelivered milestone at its deadline, or release a delivered one when the review period ends."""
        escrow = self._escrow(data["escrow"])
        agreement_id, milestone_id = int(data["agreement_id"]), int(data["milestone_id"])
        _amount, _deadline, state_value, *_ = await escrow.functions.getMilestone(agreement_id, milestone_id).call()
        state = ESCROW_MILESTONE_STATES[state_value] if state_value < len(ESCROW_MILESTONE_STATES) else str(state_value)
        if state not in ("DEPOSITED", "SUBMITTED"):
            return {"status": "stale", "state": state}
        settle_at = int(await escrow.functions.settlementTime(agreement_id, milestone_id).call())
        if settle_at > int(data["deadline"]):
            # Delivered, re-delivered or extended since this job was scheduled: a later job owns the new deadline.
            return {"status": "superseded", "state": state, "settle_at": settle_at}
        await self._wait_for_deadline(job, token, settle_at)
        fn = escrow.functions.executeDefaultSettlement(agreement_id)
        try:
            await self.sender.simulate(fn)
        except ContractLogicError as error:
            return {"status": "not_settleable", "state": state, "reason": revert_reason(error)}
        sent = await self.sender.send(fn)
        return {"status": "executed", "state": state, **sent.as_dict()}
