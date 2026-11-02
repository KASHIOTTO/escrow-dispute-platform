"""IPFS upload + local fallback cache, and the WebSocket notification hub."""
import asyncio
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from app.api.realtime import CHANNEL, NotificationHub, hub
from app.services.ipfs import cache_get, mock_cid, pin_json_to_ipfs
from tests.conftest import SAMPLE_CID, requires_db
from tests.helpers import address

UPLOADER = 1


# -------------------------------------------------------------------------------------------------- IPFS
@requires_db
async def test_upload_requires_auth_and_returns_a_cid(api, fake_pinner):
    files = {"file": ("evidence.png", b"\x89PNG-bytes", "image/png")}
    assert (await api.http.post("/api/v1/ipfs/upload", files=files)).status_code == 401
    response = await api.post("/api/v1/ipfs/upload", as_=UPLOADER, files=files)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["cid"] == SAMPLE_CID and body["ipfs_url"] == f"ipfs://{SAMPLE_CID}"
    assert body["gateway_url"].endswith(f"/ipfs/{SAMPLE_CID}") and body["size_bytes"] == len(b"\x89PNG-bytes")
    assert fake_pinner.calls[0]["metadata"]["uploaded_by"] == address(UPLOADER)


@requires_db
async def test_mock_upload_is_served_back_from_the_local_cache(api, monkeypatch, tmp_path):
    monkeypatch.setenv("IPFS_MOCK", "true")
    monkeypatch.setenv("IPFS_CACHE_DIR", str(tmp_path))
    content = b"%PDF-1.7 evidence"
    response = await api.post("/api/v1/ipfs/upload", as_=UPLOADER, files={"file": ("e.pdf", content, "application/pdf")})
    cid = response.json()["cid"]
    assert cid == mock_cid(content)

    served = await api.http.get(f"/api/v1/ipfs/{cid}")
    assert served.status_code == 200 and served.content == content
    assert served.headers["content-type"] == "application/pdf"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["content-security-policy"].startswith("sandbox")
    assert served.headers["content-disposition"].startswith("inline")


@requires_db
async def test_active_content_is_served_as_a_download(api, monkeypatch, tmp_path):
    monkeypatch.setenv("IPFS_MOCK", "true")
    monkeypatch.setenv("IPFS_CACHE_DIR", str(tmp_path))
    html = b"<script>alert(1)</script>"
    cid = (await api.post("/api/v1/ipfs/upload", as_=UPLOADER,
                          files={"file": ("x.html", html, "text/html")})).json()["cid"]
    served = await api.http.get(f"/api/v1/ipfs/{cid}")
    assert served.headers["content-type"] == "application/octet-stream"
    assert served.headers["content-disposition"].startswith("attachment")


def test_uncached_cids_redirect_to_the_gateway_and_bad_cids_are_rejected(client, monkeypatch):
    monkeypatch.setenv("IPFS_GATEWAY_URL", "https://gateway.example/")
    monkeypatch.delenv("IPFS_CACHE_DIR", raising=False)
    response = client.get(f"/api/v1/ipfs/{SAMPLE_CID}", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == f"https://gateway.example/ipfs/{SAMPLE_CID}"
    assert client.get("/api/v1/ipfs/..%2F..%2Fetc%2Fpasswd").status_code in (404, 422)
    assert client.get("/api/v1/ipfs/short").status_code == 422


async def test_pinned_json_is_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("IPFS_MOCK", "true")
    monkeypatch.setenv("IPFS_CACHE_DIR", str(tmp_path))
    cid = await pin_json_to_ipfs({"name": "Evidence", "description": "d", "fileURI": "/ipfs/x"})
    path, meta = cache_get(cid)
    assert json.loads(path.read_text())["name"] == "Evidence" and meta["content_type"] == "application/json"
    assert cache_get("../../etc/passwd") is None


# ------------------------------------------------------------------------------------------ notifications
def _event(*participants):
    return {"type": "chain_event", "event": "MilestoneFunded", "participants": list(participants)}


async def test_hub_delivers_only_to_participants_and_drops_oldest_when_full():
    local = NotificationHub()
    sub_a, queue_a = local.subscribe(address(0))
    _sub_b, queue_b = local.subscribe(address(1))
    assert local.dispatch(_event(address(0).lower())) == 1
    assert queue_a.qsize() == 1 and queue_b.qsize() == 0
    for i in range(150):
        local.dispatch({**_event(address(0)), "seq": i})
    assert queue_a.qsize() == 100
    # The oldest messages were dropped: the queue now holds the 100 most recent.
    first = queue_a.get_nowait()
    assert first["seq"] == 50
    local.unsubscribe(sub_a)
    assert local.dispatch(_event(address(0))) == 0 and local.subscriber_count == 1


def test_websocket_requires_a_token(client):
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": "garbage"})
        assert ws.receive_json() == {"type": "error", "detail": "authentication required"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_websocket_streams_events_for_the_signed_in_wallet(client, monkeypatch):
    import uuid

    from app.auth.tokens import issue_access_token

    monkeypatch.setenv("JWT_SECRET", "w" * 48)
    monkeypatch.delenv("REDIS_URL", raising=False)
    token, _ = issue_access_token(address(1), uuid.uuid4(), 31337)
    subscribers_before = hub.subscriber_count
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"type": "auth", "token": token})
        assert ws.receive_json() == {"type": "ready", "address": address(1)}
        client.portal.call(lambda: _dispatch_soon([_event(address(0)), _event(address(1))]))
        message = ws.receive_json()
        assert message["participants"] == [address(1)]
    assert hub.subscriber_count == subscribers_before  # unsubscribed on disconnect


async def _dispatch_soon(messages):
    await asyncio.sleep(0.05)
    for message in messages:
        hub.dispatch(message)


def test_websocket_relays_redis_notifications(client, monkeypatch, redis_sync_url):
    """End to end: indexer-style PUBLISH on Redis -> API subscriber -> the right WebSocket."""
    import uuid

    from redis import Redis

    from app.auth.tokens import issue_access_token

    monkeypatch.setenv("JWT_SECRET", "w" * 48)
    monkeypatch.setenv("REDIS_URL", redis_sync_url)
    token, _ = issue_access_token(address(2), uuid.uuid4(), 31337)
    publisher = Redis.from_url(redis_sync_url)
    try:
        with client.websocket_connect(f"/api/v1/ws?token={token}") as ws:
            assert ws.receive_json()["type"] == "ready"
            for _ in range(50):  # wait until the hub's SUBSCRIBE has reached Redis
                if publisher.pubsub_numsub(CHANNEL)[0][1] > 0:
                    break
                client.portal.call(asyncio.sleep, 0.05)
            publisher.publish(CHANNEL, json.dumps(_event(address(3))))
            publisher.publish(CHANNEL, json.dumps({**_event(address(2)), "event": "DisputeRaised"}))
            assert ws.receive_json()["event"] == "DisputeRaised"
    finally:
        publisher.close()
        client.portal.call(hub.close)


@pytest.fixture
def redis_sync_url():
    from tests.conftest import TEST_REDIS_URL

    if not TEST_REDIS_URL:
        pytest.skip("Set TEST_REDIS_URL to run Redis tests")
    return TEST_REDIS_URL