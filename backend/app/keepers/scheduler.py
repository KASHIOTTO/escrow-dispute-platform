"""Keeper scheduler: turns deadline-setting contract events into delayed BullMQ jobs.

Escrow (MilestoneEscrow)
* MilestoneFunded / MilestoneDeadlineExtended -> milestone.default_settlement at the delivery deadline
  (nothing delivered: the client is refunded)
* MilestoneSubmitted -> milestone.default_settlement when the review period ends (no answer from the client: the
  contractor is paid)

Court (JurorCourt), once per round, on JurorsDrawn
* dispute.phase_transition at the commit deadline  (announces REVEAL)
* dispute.phase_transition at the reveal deadline  (announces APPEAL and slashes jurors who did not reveal)
* dispute.execute_ruling when the appeal window closes (final ruling, juror rewards, escrow payout)

The block cursor lives in Redis next to the queue, so a restarted scheduler resumes where it stopped; deterministic
job ids make re-scans harmless, and the processor re-checks the chain before acting.
"""
from __future__ import annotations
import hashlib
import logging
import time
from typing import Any
from bullmq import Queue
from web3 import AsyncWeb3
from app.chain.abi import ALL_COURT_EVENTS, COURT_ABI, ESCROW_ABI, ESCROW_EVENTS, topic0
from app.keepers import jobs
from app.keepers.settings import KeeperSettings

logger = logging.getLogger("escrow.keepers.scheduler")

FUNDED_TOPIC = topic0(ESCROW_EVENTS["MilestoneFunded"])
EXTENDED_TOPIC = topic0(ESCROW_EVENTS["MilestoneDeadlineExtended"])
SUBMITTED_TOPIC = topic0(ESCROW_EVENTS["MilestoneSubmitted"])
JURORS_DRAWN = next(e for e in ALL_COURT_EVENTS if e["name"] == "JurorsDrawn")
DRAWN_TOPIC = topic0(JURORS_DRAWN)
ESCROW_TOPICS = (FUNDED_TOPIC, EXTENDED_TOPIC, SUBMITTED_TOPIC)
KEEP_COMPLETED = {"age": 7 * 24 * 3600, "count": 10_000}
KEEP_FAILED = {"age": 30 * 24 * 3600}


def cursor_key(chain_id: int, settings: KeeperSettings) -> str:
    contracts = ",".join(sorted(a.lower() for a in (settings.escrow_address, *settings.court_addresses)))
    return f"keeper:{chain_id}:{hashlib.sha256(contracts.encode()).hexdigest()[:16]}:last_block"


class KeeperScheduler:
    def __init__(self, w3: AsyncWeb3, queue: Queue, settings: KeeperSettings, redis, *,
                 clock=time.time) -> None:
        self.w3 = w3
        self.queue = queue
        self.settings = settings
        self.redis = redis  # redis.asyncio client holding the block cursor
        self.clock = clock
        self.escrow_address = AsyncWeb3.to_checksum_address(settings.escrow_address)
        self.court_addresses = tuple(AsyncWeb3.to_checksum_address(a) for a in settings.court_addresses)
        self.escrow = w3.eth.contract(address=self.escrow_address, abi=ESCROW_ABI)
        self.court = w3.eth.contract(abi=COURT_ABI)
        self._chain_id: int | None = None

    async def chain_id(self) -> int:
        if self._chain_id is None:
            self._chain_id = await self.w3.eth.chain_id
        return self._chain_id

    async def _cursor(self) -> int | None:
        value = await self.redis.get(cursor_key(await self.chain_id(), self.settings))
        return int(value) if value is not None else None

    async def rewind(self, block: int | None = None) -> None:
        """Re-scan from `block` (default: the configured start block) on the next poll."""
        key = cursor_key(await self.chain_id(), self.settings)
        if block is None:
            await self.redis.delete(key)
        else:
            await self.redis.set(key, block - 1)

    async def poll_once(self) -> int:
        """Schedule jobs for every deadline event in confirmed blocks after the cursor. Returns jobs scheduled."""
        head = await self.w3.eth.block_number - self.settings.confirmations
        last = await self._cursor()
        from_block = self.settings.start_block if last is None else last + 1
        scheduled = 0
        addresses = [self.escrow_address, *self.court_addresses]
        topics = [*ESCROW_TOPICS] + ([DRAWN_TOPIC] if self.court_addresses else [])
        while from_block <= head:
            to_block = min(from_block + self.settings.batch_size - 1, head)
            logs = await self.w3.eth.get_logs({"address": addresses if len(addresses) > 1 else addresses[0],
                                               "topics": [topics], "fromBlock": from_block, "toBlock": to_block})
            for log in sorted(logs, key=lambda item: (item["blockNumber"], item["logIndex"])):
                scheduled += await self._schedule_for(log)
            await self.redis.set(cursor_key(await self.chain_id(), self.settings), to_block)
            from_block = to_block + 1
        return scheduled

    async def _schedule_for(self, log: Any) -> int:
        topic = AsyncWeb3.to_hex(log["topics"][0]).lower()
        source = AsyncWeb3.to_checksum_address(log["address"])
        chain_id = await self.chain_id()
        if source == self.escrow_address and topic in (FUNDED_TOPIC, EXTENDED_TOPIC):
            event = self.escrow.events.MilestoneFunded if topic == FUNDED_TOPIC \
                else self.escrow.events.MilestoneDeadlineExtended
            args = event().process_log(log)["args"]
            return await self._add(*jobs.default_settlement(
                chain_id, source, int(args["agreementId"]), int(args["milestoneId"]), int(args["deadline"])))
        if source == self.escrow_address and topic == SUBMITTED_TOPIC:
            args = self.escrow.events.MilestoneSubmitted().process_log(log)["args"]
            agreement_id, milestone_id = int(args["agreementId"]), int(args["milestoneId"])
            # End of the review period as the contract sees it now (0: already approved, disputed or refunded).
            settle_at = int(await self.escrow.functions.settlementTime(agreement_id, milestone_id).call())
            if settle_at == 0:
                return 0
            return await self._add(*jobs.default_settlement(chain_id, source, agreement_id, milestone_id, settle_at))
        if source in self.court_addresses and topic == DRAWN_TOPIC:
            args = self.court.events.JurorsDrawn().process_log(log)["args"]
            dispute_id, round_ = int(args["disputeID"]), int(args["roundIndex"])
            commit, reveal = int(args["commitDeadline"]), int(args["revealDeadline"])
            court = self.w3.eth.contract(address=source, abi=COURT_ABI)
            appeal = int((await court.functions.getRound(dispute_id, round_).call())[4])
            added = await self._add(*jobs.phase_transition(chain_id, source, dispute_id, round_, "COMMIT", commit))
            added += await self._add(*jobs.phase_transition(chain_id, source, dispute_id, round_, "REVEAL", reveal))
            added += await self._add(*jobs.execute_ruling(chain_id, source, dispute_id, round_, max(appeal, reveal)))
            return added
        return 0

    async def _chain_time(self) -> int:
        try:
            return int((await self.w3.eth.get_block("pending"))["timestamp"])
        except Exception:  # RPCs without "pending" support
            return int((await self.w3.eth.get_block("latest"))["timestamp"])

    async def _add(self, name: str, data: dict[str, Any], job_id: str) -> int:
        fire_at = data["deadline"] + self.settings.grace_seconds
        delay_ms = max(0, int((fire_at - await self._chain_time()) * 1000))
        await self.queue.add(name, data, {
            "jobId": job_id,  # an existing job with this id makes this a no-op
            "delay": delay_ms,
            "attempts": self.settings.max_attempts,
            "backoff": {"type": "exponential", "delay": self.settings.backoff_ms},
            "removeOnComplete": KEEP_COMPLETED,
            "removeOnFail": KEEP_FAILED,
        })
        logger.info("Scheduled %s in %.1fs", job_id, delay_ms / 1000)
        return 1

    