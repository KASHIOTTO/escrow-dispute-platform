"""Sign-In with Ethereum (EIP-4361): message parsing and verification.

The frontend builds the message (viem's createSiweMessage produces exactly this format), the wallet signs it with
personal_sign (EIP-191), and the backend checks the message fields, the signature and the single-use nonce before
issuing a JWT. Only externally owned accounts are supported (no EIP-1271 contract-wallet signatures).
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

HEADER_SUFFIX = " wants you to sign in with your Ethereum account:"
_HEADER = re.compile(
    r"^(?:(?P<scheme>[a-zA-Z][a-zA-Z0-9+\-.]*)://)?(?P<domain>[^\s/?#]+)" + re.escape(HEADER_SUFFIX) + r"$"
)
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_NONCE = re.compile(r"^[a-zA-Z0-9]{8,}$")
_SIGNATURE = re.compile(r"^0x[0-9a-fA-F]{130}$")


class SiweError(ValueError):
    """The message is malformed or fails verification. str(exc) is safe to return to the client."""


@dataclass(frozen=True)
class SiweMessage:
    domain: str
    address: str
    uri: str
    version: str
    chain_id: int
    nonce: str
    issued_at: datetime
    scheme: str | None = None
    statement: str | None = None
    expiration_time: datetime | None = None
    not_before: datetime | None = None
    request_id: str | None = None
    resources: tuple[str, ...] = field(default_factory=tuple)


def _parse_time(value: str, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SiweError(f"{name} is not an RFC 3339 timestamp") from exc
    if parsed.tzinfo is None:
        raise SiweError(f"{name} must include a timezone")
    return parsed.astimezone(timezone.utc)


def parse_message(message: str) -> SiweMessage:
    """Parse an EIP-4361 message. Raises SiweError on any deviation from the ABNF layout."""
    if not isinstance(message, str) or not message:
        raise SiweError("message is empty")
    lines = message.split("\n")
    header = _HEADER.match(lines[0])
    if not header:
        raise SiweError("first line must be '<domain> wants you to sign in with your Ethereum account:'")
    if len(lines) < 9:
        raise SiweError("message is incomplete")
    address = lines[1]
    if not _ADDRESS.match(address):
        raise SiweError("second line must be a 0x-prefixed Ethereum address")
    if not Web3.is_checksum_address(address):
        raise SiweError("address must be EIP-55 checksummed")
    if lines[2] != "":
        raise SiweError("expected an empty line after the address")

    statement: str | None = None
    if lines[3] == "":
        cursor = 4
    else:
        statement = lines[3]
        if lines[4] != "":
            raise SiweError("expected an empty line after the statement")
        cursor = 5

    def take(tag: str, required: bool = True) -> str | None:
        nonlocal cursor
        prefix = f"{tag}: "
        if cursor < len(lines) and lines[cursor].startswith(prefix):
            cursor += 1
            return lines[cursor - 1][len(prefix):]
        if required:
            raise SiweError(f"missing '{tag}' field")
        return None

    uri = take("URI")
    version = take("Version")
    chain_id_raw = take("Chain ID")
    nonce = take("Nonce")
    issued_at_raw = take("Issued At")
    expiration_raw = take("Expiration Time", required=False)
    not_before_raw = take("Not Before", required=False)
    request_id = take("Request ID", required=False)

    resources: list[str] = []
    if cursor < len(lines) and lines[cursor] == "Resources:":
        cursor += 1
        while cursor < len(lines) and lines[cursor].startswith("- "):
            resources.append(lines[cursor][2:])
            cursor += 1
    if cursor != len(lines):
        raise SiweError(f"unexpected content on line {cursor + 1}")

    if not uri or not urlsplit(uri).scheme:
        raise SiweError("URI must be an absolute URI")
    if version != "1":
        raise SiweError("Version must be 1")
    if not chain_id_raw or not chain_id_raw.isdigit():
        raise SiweError("Chain ID must be a positive integer")
    if not nonce or not _NONCE.match(nonce):
        raise SiweError("Nonce must be at least 8 alphanumeric characters")

    return SiweMessage(
        domain=header.group("domain"),
        scheme=header.group("scheme"),
        address=address,
        statement=statement,
        uri=uri,
        version=version,
        chain_id=int(chain_id_raw),
        nonce=nonce,
        issued_at=_parse_time(issued_at_raw or "", "Issued At"),
        expiration_time=_parse_time(expiration_raw, "Expiration Time") if expiration_raw else None,
        not_before=_parse_time(not_before_raw, "Not Before") if not_before_raw else None,
        request_id=request_id,
        resources=tuple(resources),
    )


def recover_signer(message: str, signature: str) -> str:
    """Return the checksummed address that produced an EIP-191 personal_sign signature over `message`."""
    if not isinstance(signature, str) or not _SIGNATURE.match(signature):
        raise SiweError("signature must be a 65-byte 0x-prefixed hex string")
    try:
        return Account.recover_message(encode_defunct(text=message), signature=signature)
    except Exception as exc:  # malformed v/r/s values
        raise SiweError("signature could not be verified") from exc


def verify_message(
    message: str,
    signature: str,
    *,
    allowed_domains: list[str],
    allowed_chain_ids: list[int],
    now: datetime | None = None,
    max_age: timedelta = timedelta(minutes=10),
    clock_skew: timedelta = timedelta(seconds=60),
) -> SiweMessage:
    """Validate everything except the nonce (the caller consumes it atomically after this succeeds)."""
    parsed = parse_message(message)
    now = now or datetime.now(timezone.utc)

    if parsed.domain.lower() not in {d.lower() for d in allowed_domains}:
        raise SiweError(f"domain '{parsed.domain}' is not allowed to sign in to this API")
    if parsed.scheme is not None and parsed.scheme.lower() not in {"http", "https"}:
        raise SiweError("scheme must be http or https")
    if parsed.chain_id not in allowed_chain_ids:
        raise SiweError(f"chain {parsed.chain_id} is not supported")
    if parsed.issued_at > now + clock_skew:
        raise SiweError("message was issued in the future")
    if now - parsed.issued_at > max_age:
        raise SiweError("message is too old; request a new nonce")
    if parsed.expiration_time is not None and parsed.expiration_time <= now:
        raise SiweError("message has expired")
    if parsed.not_before is not None and parsed.not_before > now + clock_skew:
        raise SiweError("message is not valid yet")

    signer = recover_signer(message, signature)
    if signer != parsed.address:
        raise SiweError("signature does not match the address in the message")
    return parsed


def build_message(
    *,
    domain: str,
    address: str,
    uri: str,
    chain_id: int,
    nonce: str,
    issued_at: datetime,
    statement: str | None = None,
    expiration_time: datetime | None = None,
) -> str:
    """Build an EIP-4361 message (used by tests and scripts; the frontend uses viem's createSiweMessage)."""

    def ts(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    lines = [f"{domain}{HEADER_SUFFIX}", address, ""]
    if statement:
        lines += [statement, ""]
    else:
        lines += [""]
    lines += [f"URI: {uri}", "Version: 1", f"Chain ID: {chain_id}", f"Nonce: {nonce}", f"Issued At: {ts(issued_at)}"]
    if expiration_time is not None:
        lines.append(f"Expiration Time: {ts(expiration_time)}")
    return "\n".join(lines)