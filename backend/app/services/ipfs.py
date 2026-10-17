"""Off-chain IPFS proxy: pins uploads to Pinata so browser clients never hold Pinata credentials."""
import hashlib
import json
from typing import Any, Mapping

import httpx
from fastapi import HTTPException, UploadFile, status

from app.core.cid import b58encode
from app.core.config import env_bool, env_float, env_int, env_str

DEFAULT_PINATA_BASE_URL = "https://api.pinata.cloud"
DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Pinata caps pin metadata at 10 key-values; keep values short so long descriptions never break a pin.
MAX_KEYVALUES = 10
MAX_KEYVALUE_LENGTH = 256


def _auth_headers() -> dict[str, str]:
    jwt = env_str("PINATA_JWT")
    if jwt:
        return {"Authorization": f"Bearer {jwt}"}
    api_key, secret = env_str("PINATA_API_KEY"), env_str("PINATA_SECRET_API_KEY")
    if not api_key or not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="IPFS pinning is not configured (set PINATA_JWT or PINATA_API_KEY + PINATA_SECRET_API_KEY)",
        )
    return {"pinata_api_key": api_key, "pinata_secret_api_key": secret}


def _keyvalues(metadata: Mapping[str, Any] | None) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, value in (metadata or {}).items():
        if value is None or len(cleaned) >= MAX_KEYVALUES:
            continue
        cleaned[str(key)[:MAX_KEYVALUE_LENGTH]] = str(value)[:MAX_KEYVALUE_LENGTH]
    return cleaned


def mock_cid(content: bytes) -> str:
    """Deterministic CIDv0-shaped id (base58(0x1220 || sha256)) for IPFS_MOCK=true dev/E2E runs only."""
    return b58encode(b"\x12\x20" + hashlib.sha256(content).digest())


async def _post_to_pinata(path: str, client: httpx.AsyncClient | None, **request_kwargs: Any) -> str:
    url = f"{env_str('PINATA_BASE_URL', DEFAULT_PINATA_BASE_URL).rstrip('/')}{path}"
    try:
        if client is not None:
            response = await client.post(url, **request_kwargs)
        else:
            async with httpx.AsyncClient(timeout=env_float("PINATA_TIMEOUT_SECONDS", 60.0)) as owned_client:
                response = await owned_client.post(url, **request_kwargs)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="IPFS pinning service unreachable") from exc

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Pinata rejected the request (HTTP {response.status_code})",
        )
    cid = response.json().get("IpfsHash")
    if not cid:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Pinata response did not include a CID")
    return cid


async def pin_file_to_ipfs(
    file: UploadFile,
    metadata: Mapping[str, Any] | None = None,
    *,
    name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Upload a binary file to Pinata with JSON metadata and return its CIDv0 ("Qm...")."""
    content = await file.read()
    max_bytes = env_int("MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES)
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,  # Content Too Large
            detail=f"File exceeds the {max_bytes}-byte upload limit",
        )
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")

    if env_bool("IPFS_MOCK"):
        return mock_cid(content)

    filename = file.filename or "deliverable"
    pinata_metadata = {"name": (name or filename)[:MAX_KEYVALUE_LENGTH], "keyvalues": _keyvalues(metadata)}
    return await _post_to_pinata(
        "/pinning/pinFileToIPFS",
        client,
        headers=_auth_headers(),
        files={"file": (filename, content, file.content_type or "application/octet-stream")},
        data={
            "pinataMetadata": json.dumps(pinata_metadata),
            # CIDv0 keeps the digest recoverable from the bytes32 stored by MilestoneEscrow.submitMilestone.
            "pinataOptions": json.dumps({"cidVersion": 0}),
        },
    )


async def pin_json_to_ipfs(
    json_data: Mapping[str, Any],
    *,
    name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> str:
    if env_bool("IPFS_MOCK"):
        return mock_cid(json.dumps(json_data, sort_keys=True).encode())
    body: dict[str, Any] = {"pinataContent": json_data, "pinataOptions": {"cidVersion": 0}}
    if name:
        body["pinataMetadata"] = {"name": name[:MAX_KEYVALUE_LENGTH]}
    return await _post_to_pinata("/pinning/pinJSONToIPFS", client, headers=_auth_headers(), json=body)
