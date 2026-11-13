"""Live-chain fixtures: a throwaway Anvil node per test plus the Solidity test doubles.

These tests need Foundry (anvil + forge), PostgreSQL (TEST_DATABASE_URL) and Redis (TEST_REDIS_URL); they are
skipped when any of them is missing. Deselect them with `pytest -m "not chain"`.
"""
from __future__ import annotations
import asyncio
import socket
import subprocess
from dataclasses import dataclass, field
from typing import Any
import pytest
from eth_account import Account
from web3 import AsyncHTTPProvider, AsyncWeb3

from tests.chain.build import anvil_bin, build, toolchain_available
from tests.conftest import ANVIL_KEYS


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def artifacts():
    if not toolchain_available():
        pytest.skip("Foundry (anvil + forge) and contracts/lib submodules are required for live-chain tests")
    return build()


@dataclass
class Chain:
    w3: AsyncWeb3
    url: str
    artifacts: dict[str, Any]
    accounts: dict[int, Any] = field(default_factory=dict)

    def address(self, index: int) -> str:
        return Account.from_key(ANVIL_KEYS[index]).address

    async def deploy(self, name: str, *args, sender: int = 0):
        contract = self.w3.eth.contract(abi=self.artifacts[name]["abi"], bytecode=self.artifacts[name]["bytecode"])
        tx = await contract.constructor(*args).transact({"from": self.address(sender)})
        receipt = await self.w3.eth.wait_for_transaction_receipt(tx)
        return self.w3.eth.contract(address=receipt["contractAddress"], abi=self.artifacts[name]["abi"])

    async def send(self, fn, sender: int, value: int = 0):
        """Sends from an unlocked Anvil account; returns the receipt (asserts success).

        An explicit gas limit skips eth_estimateGas, which on an idle Anvil node simulates against the stale
        latest block and would reject calls that only become valid at the current time.
        """
        tx = await fn.transact({"from": self.address(sender), "value": value, "gas": 3_000_000})
        receipt = await self.w3.eth.wait_for_transaction_receipt(tx)
        assert receipt["status"] == 1, f"transaction reverted: {receipt}"
        return receipt

    async def now(self) -> int:
        return int((await self.w3.eth.get_block("latest"))["timestamp"])

    async def balance(self, index: int) -> int:
        return await self.w3.eth.get_balance(self.address(index))


@pytest.fixture
async def chain(artifacts):
    port = _free_port()
    proc = subprocess.Popen([anvil_bin(), "--port", str(port), "--silent"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    w3 = AsyncWeb3(AsyncHTTPProvider(url))
    try:
        for _ in range(100):
            try:
                await w3.eth.chain_id
                break
            except Exception:
                await asyncio.sleep(0.1)
        else:
            pytest.fail("anvil did not start")
        yield Chain(w3=w3, url=url, artifacts=artifacts)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def wait_for(predicate, timeout: float = 30.0, interval: float = 0.25, message: str = "condition"):
    """Polls an async predicate until it returns a truthy value (returned) or the timeout expires."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        value = await predicate()
        if value:
            return value
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"timed out after {timeout}s waiting for {message}")
        await asyncio.sleep(interval)


JURORS = (2, 3, 4)
FEE = 10**15
STAKE = 500 * 10**18


async def deploy_system(chain: Chain, *, review_period: int = 3, commit: int = 6, reveal: int = 6, appeal: int = 4):
    """MilestoneEscrow + JuryToken + one JurorCourt with three staked jurors (accounts 2, 3, 4)."""
    escrow = await chain.deploy("MilestoneEscrow", review_period)
    token = await chain.deploy("JuryToken")
    court = await chain.deploy("JurorCourt", token.address, FEE, commit, reveal, appeal)
    for juror in JURORS:
        await chain.send(token.functions.transfer(chain.address(juror), STAKE), 0)
        await chain.send(token.functions.approve(court.address, STAKE), juror)
        await chain.send(court.functions.stake(STAKE), juror)
    return escrow, token, court
