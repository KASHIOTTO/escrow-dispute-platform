import io
import json

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.core.cid import cid_v0_to_bytes32
from app.services.ipfs import mock_cid, pin_file_to_ipfs, pin_json_to_ipfs

CONTENT = b"\x89PNG\r\n\x1a\n\x00binary"


def _upload(content: bytes = CONTENT, filename: str = "design.png", content_type: str = "image/png") -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=filename, headers=Headers({"content-type": content_type}))


@pytest.fixture(autouse=True)
def pinata_env(monkeypatch):
    monkeypatch.setenv("PINATA_API_KEY", "test-key")
    monkeypatch.setenv("PINATA_SECRET_API_KEY", "test-secret")
    for name in ("PINATA_JWT", "IPFS_MOCK", "PINATA_BASE_URL", "MAX_UPLOAD_BYTES"):
        monkeypatch.delenv(name, raising=False)


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_pin_file_posts_multipart_with_metadata_and_returns_cid():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = request.headers
        captured["body"] = request.read()
        return httpx.Response(200, json={"IpfsHash": "QmTestCid", "PinSize": 10, "Timestamp": "2026-10-15T14:30:00Z"})

    async with _client(handler) as client:
        cid = await pin_file_to_ipfs(_upload(), {"agreement_id": "a-1", "skip_me": None}, name="Design v1", client=client)

    assert cid == "QmTestCid"
    assert captured["url"] == "https://api.pinata.cloud/pinning/pinFileToIPFS"
    assert captured["headers"]["pinata_api_key"] == "test-key"
    assert captured["headers"]["pinata_secret_api_key"] == "test-secret"
    assert captured["headers"]["content-type"].startswith("multipart/form-data")
    body = captured["body"]
    assert b'name="file"; filename="design.png"' in body
    assert b"Content-Type: image/png" in body
    assert CONTENT in body
    assert json.dumps({"name": "Design v1", "keyvalues": {"agreement_id": "a-1"}}).encode() in body
    assert json.dumps({"cidVersion": 0}).encode() in body


async def test_pin_file_prefers_jwt_when_configured(monkeypatch):
    monkeypatch.setenv("PINATA_JWT", "jwt-token")
    seen = {}

    def handler(request):
        seen.update(request.headers)
        return httpx.Response(200, json={"IpfsHash": "QmJwt"})

    async with _client(handler) as client:
        assert await pin_file_to_ipfs(_upload(), client=client) == "QmJwt"
    assert seen["authorization"] == "Bearer jwt-token"
    assert "pinata_api_key" not in seen


async def test_pin_file_maps_pinata_error_to_502():
    async with _client(lambda request: httpx.Response(401, json={"error": "bad key"})) as client:
        with pytest.raises(HTTPException) as exc:
            await pin_file_to_ipfs(_upload(), client=client)
    assert exc.value.status_code == 502


async def test_pin_file_maps_network_error_to_502():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    async with _client(handler) as client:
        with pytest.raises(HTTPException) as exc:
            await pin_file_to_ipfs(_upload(), client=client)
    assert exc.value.status_code == 502


async def test_pin_file_without_credentials_returns_503(monkeypatch):
    monkeypatch.delenv("PINATA_API_KEY")
    with pytest.raises(HTTPException) as exc:
        await pin_file_to_ipfs(_upload())
    assert exc.value.status_code == 503


async def test_pin_file_enforces_size_limit(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "4")
    with pytest.raises(HTTPException) as exc:
        await pin_file_to_ipfs(_upload(b"12345"))
    assert exc.value.status_code == 413


async def test_mock_mode_returns_valid_cidv0_without_network(monkeypatch):
    monkeypatch.setenv("IPFS_MOCK", "true")

    def handler(request):  # pragma: no cover - must never be called
        raise AssertionError("network used in IPFS_MOCK mode")

    async with _client(handler) as client:
        cid = await pin_file_to_ipfs(_upload(), client=client)
    assert cid == mock_cid(CONTENT)
    assert cid.startswith("Qm") and len(cid) == 46
    assert len(cid_v0_to_bytes32(cid)) == 32


async def test_pin_json_sends_pinata_content():
    captured = {}

    def handler(request):
        captured["json"] = json.loads(request.read())
        return httpx.Response(200, json={"IpfsHash": "QmJson"})

    async with _client(handler) as client:
        assert await pin_json_to_ipfs({"title": "Terms"}, name="terms", client=client) == "QmJson"
    assert captured["json"]["pinataContent"] == {"title": "Terms"}
    assert captured["json"]["pinataOptions"] == {"cidVersion": 0}
