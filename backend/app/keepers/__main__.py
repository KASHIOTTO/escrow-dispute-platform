"""Run the keepers: python -m app.keepers [--role all|scheduler|worker] [--rescan [BLOCK]] | status"""
from __future__ import annotations
import argparse
import asyncio
import json
import logging
import signal
from bullmq import Queue, Worker
from eth_account import Account
from redis.asyncio import Redis
from web3 import AsyncHTTPProvider, AsyncWeb3
from app.core.config import env_str
from app.keepers.processor import KeeperProcessor
from app.keepers.scheduler import KeeperScheduler
from app.keepers.settings import KeeperSettings
from app.keepers.tx import TxSender

logger = logging.getLogger("escrow.keepers")


async def run_scheduler(settings: KeeperSettings, stop: asyncio.Event, rescan: int | None | bool = False) -> None:
    w3 = AsyncWeb3(AsyncHTTPProvider(settings.rpc_url, request_kwargs={"timeout": 30}))
    queue = Queue(settings.queue_name, {"connection": settings.redis_url})
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    scheduler = KeeperScheduler(w3, queue, settings, redis)
    failures = 0
    try:
        while not stop.is_set():
            delay = settings.poll_interval
            try:
                if rescan is not False:
                    await scheduler.rewind(None if rescan is True else rescan)
                    logger.info("Rescanning deadline events from block %s", rescan if rescan is not True else
                                settings.start_block)
                    rescan = False
                scheduled = await scheduler.poll_once()
                if scheduled:
                    logger.info("Ensured %d keeper job(s)", scheduled)
                failures = 0
            except Exception:
                failures += 1
                delay = min(settings.poll_interval * 2**failures, 30.0)
                logger.exception("Scheduler iteration failed (attempt %s); retrying in %.1fs", failures, delay)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
    finally:
        await queue.close()
        await redis.aclose()


async def run_worker(settings: KeeperSettings, stop: asyncio.Event) -> None:
    w3 = AsyncWeb3(AsyncHTTPProvider(settings.rpc_url, request_kwargs={"timeout": 30}))
    account = Account.from_key(settings.private_key)
    processor = KeeperProcessor(w3, TxSender(w3, account, tx_timeout=settings.tx_timeout),
                                grace_seconds=settings.grace_seconds)
    # concurrency 1: a single keeper key signs transactions in nonce order.
    worker = Worker(settings.queue_name, processor, {"connection": settings.redis_url, "concurrency": 1,
                                                     "lockDuration": int(max(60, settings.tx_timeout * 2) * 1000)})
    worker.on("failed", lambda job, err: logger.warning("Keeper job %s failed (attempt %s): %s", job.id,
                                                        job.attemptsMade, err))
    logger.info("Keeper worker %s listening on queue %s", account.address, settings.queue_name)
    try:
        await stop.wait()
    finally:
        await worker.close()


async def print_status(settings: KeeperSettings) -> None:
    queue = Queue(settings.queue_name, {"connection": settings.redis_url})
    try:
        counts = await queue.getJobCounts("waiting", "active", "delayed", "completed", "failed")
        print(json.dumps({"queue": settings.queue_name, **counts}, indent=2))
    finally:
        await queue.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.keepers", description=__doc__)
    parser.add_argument("command", nargs="?", default="run", choices=["run", "status"])
    parser.add_argument("--role", choices=["all", "scheduler", "worker"], default="all")
    parser.add_argument("--rescan", nargs="?", const=True, default=False, type=int,
                        help="re-schedule deadlines from KEEPER_START_BLOCK (or the given block)")
    args = parser.parse_args()
    logging.basicConfig(level=env_str("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = KeeperSettings.from_env(require_key=args.command == "run" and args.role != "scheduler")

    if args.command == "status":
        asyncio.run(print_status(settings))
        return

    async def _main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # Windows
                pass
        tasks = []
        if args.role in ("all", "scheduler"):
            tasks.append(run_scheduler(settings, stop, args.rescan))
        if args.role in ("all", "worker"):
            tasks.append(run_worker(settings, stop))
        await asyncio.gather(*tasks)

    asyncio.run(_main())


if __name__ == "__main__":
    main()