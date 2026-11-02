"""Signing and sending keeper transactions.

Simulation and gas estimation use the "pending" block: deadlines are compared with block.timestamp, and on a chain
that produces blocks only when there is traffic (Anvil) the latest block can be minutes old, so a "latest"
simulation would wrongly report that a deadline has not passed yet.
"""
from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from eth_account.signers.local import LocalAccount
from web3 import AsyncWeb3
from web3.exceptions import ContractLogicError

logger = logging.getLogger("escrow.keepers.tx")

PUSH4 = 0x63  # EVM opcode the Solidity dispatcher uses to compare 4-byte function selectors
GAS_MULTIPLIER = 1.25


class TransactionFailed(Exception):
    """The transaction was mined but reverted (retryable: state may have moved under us)."""


@dataclass(frozen=True)
class SentTransaction:
    tx_hash: str
    block_number: int
    gas_used: int

    def as_dict(self) -> dict[str, Any]:
        return {"tx_hash": self.tx_hash, "block_number": self.block_number, "gas_used": self.gas_used}


def revert_reason(error: ContractLogicError) -> str:
    message = error.args[0] if error.args else str(error)
    return str(message).removeprefix("execution reverted: ").removeprefix("execution reverted")


def reverted_without_data(error: ContractLogicError) -> bool:
    return error.data in (None, "", "0x") and not revert_reason(error).strip(" :")


class TxSender:
    def __init__(self, w3: AsyncWeb3, account: LocalAccount, *, tx_timeout: float = 120.0) -> None:
        self.w3 = w3
        self.account = account
        self.tx_timeout = tx_timeout
        self._lock = asyncio.Lock()  # one nonce sequence per keeper key
        self._code: dict[str, bytes] = {}

    @property
    def address(self) -> str:
        return self.account.address

    async def simulate(self, fn) -> None:
        """Raises ContractLogicError (with the revert reason) if the call would revert right now."""
        try:
            await fn.call({"from": self.address}, block_identifier="pending")
        except ContractLogicError:
            raise
        except ValueError:  # RPC without "pending" support
            await fn.call({"from": self.address}, block_identifier="latest")

    async def has_function(self, address: str, selector: bytes) -> bool:
        """Heuristic: a Solidity contract exposing `selector` contains PUSH4 <selector> in its dispatcher."""
        if address not in self._code:
            self._code[address] = bytes(await self.w3.eth.get_code(AsyncWeb3.to_checksum_address(address)))
        return bytes([PUSH4]) + selector in self._code[address]

    async def _estimate(self, fn) -> int:
        try:
            return await fn.estimate_gas({"from": self.address}, block_identifier="pending")
        except ContractLogicError:
            raise
        except ValueError:
            return await fn.estimate_gas({"from": self.address})

    async def send(self, fn) -> SentTransaction:
        async with self._lock:
            gas = await self._estimate(fn)
            nonce = await self.w3.eth.get_transaction_count(self.address, "pending")
            tx = await fn.build_transaction({
                "from": self.address,
                "nonce": nonce,
                "gas": int(gas * GAS_MULTIPLIER),
                "chainId": await self.w3.eth.chain_id,
            })
            signed = self.account.sign_transaction(tx)
            tx_hash = await self.w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = await self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=self.tx_timeout, poll_latency=0.5)
        sent = SentTransaction(AsyncWeb3.to_hex(tx_hash), int(receipt["blockNumber"]), int(receipt["gasUsed"]))
        if receipt["status"] != 1:
            raise TransactionFailed(f"transaction {sent.tx_hash} reverted")
        logger.info("Keeper tx %s mined in block %s (gas %s)", sent.tx_hash, sent.block_number, sent.gas_used)
        return sent