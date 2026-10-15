"""Conversions between IPFS CIDv0 strings ("Qm...") and the bytes32 stored on-chain.

A CIDv0 is base58btc(0x12 0x20 || sha256-digest). MilestoneEscrow stores only the 32-byte
digest, so the prefix is stripped before submitMilestone() and restored when indexing.
The frontend mirror of this module is frontend/src/lib/cid.ts.
"""
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {char: i for i, char in enumerate(_ALPHABET)}
_SHA256_MULTIHASH_PREFIX = b"\x12\x20"


def b58encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _ALPHABET[remainder] + encoded
    leading_zeros = len(data) - len(data.lstrip(b"\x00"))
    return "1" * leading_zeros + encoded


def b58decode(value: str) -> bytes:
    number = 0
    for char in value:
        if char not in _INDEX:
            raise ValueError(f"invalid base58 character {char!r}")
        number = number * 58 + _INDEX[char]
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    leading_zeros = len(value) - len(value.lstrip("1"))
    return b"\x00" * leading_zeros + body


def cid_v0_to_bytes32(cid: str) -> bytes:
    raw = b58decode(cid)
    if len(raw) != 34 or raw[:2] != _SHA256_MULTIHASH_PREFIX:
        raise ValueError("not a CIDv0 (sha2-256 multihash)")
    return raw[2:]


def bytes32_to_cid_v0(digest: bytes) -> str:
    if len(digest) != 32:
        raise ValueError("digest must be exactly 32 bytes")
    return b58encode(_SHA256_MULTIHASH_PREFIX + digest)
