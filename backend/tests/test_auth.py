"""Sign-In with Ethereum, JWT issuing and route protection."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.auth.siwe import SiweError, build_message, parse_message, verify_message
from app.auth.store import MemoryAuthStore, new_nonce
from app.auth.tokens import decode_access_token, issue_access_token
from tests.conftest import requires_db
from tests.helpers import CHAIN_ID, DOMAIN, address, sign

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def _message(**overrides):
    params = dict(domain=DOMAIN, address=address(0), uri=f"http://{DOMAIN}", chain_id=CHAIN_ID,
                  nonce="abcDEF123456", issued_at=NOW, statement="Sign in to Milestone Escrow")
    params.update(overrides)
    return build_message(**params)


def _verify(message, signature, **kwargs):
    defaults = dict(allowed_domains=[DOMAIN], allowed_chain_ids=[CHAIN_ID], now=NOW + timedelta(seconds=5))
    defaults.update(kwargs)
    return verify_message(message, signature, **defaults)


# ------------------------------------------------------------------------------------------------ parser
def test_parse_round_trips_all_fields():
    msg = _message(expiration_time=NOW + timedelta(minutes=5))
    parsed = parse_message(msg)
    assert parsed.domain == DOMAIN and parsed.address == address(0)
    assert parsed.statement == "Sign in to Milestone Escrow"
    assert parsed.chain_id == CHAIN_ID and parsed.nonce == "abcDEF123456" and parsed.version == "1"
    assert parsed.issued_at == NOW and parsed.expiration_time == NOW + timedelta(minutes=5)


def test_parse_accepts_viem_layout_without_statement_and_with_optional_fields():
    # Byte-for-byte what viem's createSiweMessage emits (no statement => two blank lines).
    msg = (f"https://{DOMAIN} wants you to sign in with your Ethereum account:\n{address(1)}\n\n\n"
           f"URI: https://{DOMAIN}/app\nVersion: 1\nChain ID: 421614\nNonce: 12345678\n"
           "Issued At: 2026-10-30T12:00:00.000Z\nNot Before: 2026-10-30T11:59:00.000Z\nRequest ID: req-1\n"
           "Resources:\n- ipfs://QmXoypizjW3WknFiJnKLwHCnL72vedxjQkDDP1mXWo6uco\n- https://example.com/terms")
    parsed = parse_message(msg)
    assert parsed.scheme == "https" and parsed.statement is None and parsed.chain_id == 421614
    assert parsed.request_id == "req-1" and len(parsed.resources) == 2
    assert parsed.not_before == NOW - timedelta(minutes=1)


@pytest.mark.parametrize("mutate, error", [
    (lambda m: m.replace(" wants you to sign in", " wants to sign in"), "first line"),
    (lambda m: m.replace(address(0), address(0).lower()), "checksummed"),
    (lambda m: m.replace("Version: 1", "Version: 2"), "Version"),
    (lambda m: m.replace("Nonce: abcDEF123456", "Nonce: short"), "Nonce"),
    (lambda m: m.replace("Chain ID: 31337", "Chain ID: abc"), "Chain ID"),
    (lambda m: m + "\nUnexpected: field", "unexpected content"),
    (lambda m: m.replace("URI: http://localhost:5173\n", ""), "URI"),
    (lambda m: m.replace("Issued At: 2026-10-30T12:00:00.000Z", "Issued At: yesterday"), "RFC 3339"),
    (lambda m: m.split("\n", 3)[0], "incomplete"),
])
def test_parse_rejects_malformed_messages(mutate, error):
    with pytest.raises(SiweError, match=error):
        parse_message(mutate(_message()))


# ---------------------------------------------------------------------------------------------- verifier
def test_verify_accepts_a_valid_signature():
    msg = _message()
    assert _verify(msg, sign(msg, 0)).address == address(0)


@pytest.mark.parametrize("kwargs, message_overrides, signer, error", [
    ({"allowed_domains": ["app.example.com"]}, {}, 0, "domain"),
    ({"allowed_chain_ids": [42161]}, {}, 0, "chain 31337"),
    ({}, {}, 1, "does not match"),                                               # signed by someone else
    ({"now": NOW + timedelta(hours=1)}, {}, 0, "too old"),
    ({"now": NOW - timedelta(minutes=5)}, {}, 0, "future"),
    ({}, {"expiration_time": NOW}, 0, "expired"),
])
def test_verify_rejects(kwargs, message_overrides, signer, error):
    msg = _message(**message_overrides)
    with pytest.raises(SiweError, match=error):
        _verify(msg, sign(msg, signer), **kwargs)


def test_verify_rejects_malformed_signatures():
    msg = _message()
    with pytest.raises(SiweError, match="65-byte"):
        _verify(msg, "0x1234")
    with pytest.raises(SiweError, match="could not be verified"):
        _verify(msg, "0x" + "00" * 65)


def test_verify_rejects_a_message_edited_after_signing():
    msg = _message()
    signature = sign(msg, 0)
    with pytest.raises(SiweError, match="does not match"):
        _verify(msg.replace("Sign in to Milestone Escrow", "Approve 100 ETH"), signature)


# -------------------------------------------------------------------------------------------- tokens/store
def test_jwt_round_trip_and_claims(monkeypatch):
    import uuid

    monkeypatch.setenv("JWT_SECRET", "s" * 48)
    user_id = uuid.uuid4()
    token, principal = issue_access_token(address(0), user_id, CHAIN_ID)
    decoded = decode_access_token(token)
    assert decoded == principal
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["sub"] == address(0) and claims["iss"] == "escrow-backend" and claims["aud"] == "escrow-frontend"


def test_jwt_rejects_expired_foreign_and_unsigned_tokens(monkeypatch):
    import uuid

    from app.auth.tokens import TokenError

    monkeypatch.setenv("JWT_SECRET", "s" * 48)
    expired, _ = issue_access_token(address(0), uuid.uuid4(), CHAIN_ID, now=datetime.now(timezone.utc) - timedelta(days=2))
    with pytest.raises(TokenError, match="expired"):
        decode_access_token(expired)
    foreign = jwt.encode({"sub": address(0), "uid": str(uuid.uuid4()), "jti": "x", "exp": 9_999_999_999,
                          "iat": 1, "iss": "escrow-backend", "aud": "escrow-frontend"}, "o" * 48, algorithm="HS256")
    with pytest.raises(TokenError, match="Invalid"):
        decode_access_token(foreign)
    unsigned = jwt.encode({"sub": address(0)}, None, algorithm="none")
    with pytest.raises(TokenError, match="Invalid"):
        decode_access_token(unsigned)


async def test_memory_store_nonces_are_single_use_and_expire():
    store = MemoryAuthStore()
    nonce = new_nonce()
    assert len(nonce) == 24 and nonce.isalnum()
    await store.put_nonce(nonce, ttl_seconds=60)
    assert await store.consume_nonce(nonce) is True
    assert await store.consume_nonce(nonce) is False
    await store.put_nonce("expiredNonce1", ttl_seconds=-1)
    assert await store.consume_nonce("expiredNonce1") is False
    await store.revoke("jti-1", int(datetime.now(timezone.utc).timestamp()) + 60)
    assert await store.is_revoked("jti-1") and not await store.is_revoked("jti-2")


async def test_redis_store_matches_memory_semantics(redis_url):
    from app.auth.store import RedisAuthStore

    store = RedisAuthStore(redis_url, prefix=f"test-auth-{new_nonce(8)}")
    try:
        nonce = new_nonce()
        await store.put_nonce(nonce, 60)
        assert await store.consume_nonce(nonce) is True
        assert await store.consume_nonce(nonce) is False
        await store.revoke("jti-r", int(datetime.now(timezone.utc).timestamp()) + 60)
        assert await store.is_revoked("jti-r") and not await store.is_revoked("jti-other")
    finally:
        await store.close()


# ------------------------------------------------------------------------------------------------- HTTP
@requires_db
async def test_sign_in_issues_a_jwt_and_creates_the_user(api):
    message = await api.siwe_message(2)
    response = await api.http.post("/api/v1/auth/verify", json={"message": message, "signature": sign(message, 2)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["address"] == address(2) and body["token_type"] == "bearer" and body["chain_id"] == CHAIN_ID
    me = await api.http.get("/api/v1/users/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["wallet_address"] == address(2) and me.json()["id"] == body["user_id"]


@requires_db
async def test_nonce_cannot_be_replayed(api):
    message = await api.siwe_message(2)
    payload = {"message": message, "signature": sign(message, 2)}
    assert (await api.http.post("/api/v1/auth/verify", json=payload)).status_code == 200
    replay = await api.http.post("/api/v1/auth/verify", json=payload)
    assert replay.status_code == 401 and "nonce" in replay.json()["detail"]


@requires_db
async def test_unknown_nonce_wrong_domain_and_wrong_signer_are_rejected(api):
    forged = build_message(domain=DOMAIN, address=address(2), uri=f"http://{DOMAIN}", chain_id=CHAIN_ID,
                           nonce="neverIssued123", issued_at=datetime.now(timezone.utc))
    response = await api.http.post("/api/v1/auth/verify", json={"message": forged, "signature": sign(forged, 2)})
    assert response.status_code == 401 and "nonce" in response.json()["detail"]

    phishing = await api.siwe_message(2, domain="evil.example.com")
    response = await api.http.post("/api/v1/auth/verify", json={"message": phishing, "signature": sign(phishing, 2)})
    assert response.status_code == 401 and "domain" in response.json()["detail"]

    impersonation = await api.siwe_message(2)
    response = await api.http.post("/api/v1/auth/verify",
                                   json={"message": impersonation, "signature": sign(impersonation, 3)})
    assert response.status_code == 401 and "does not match" in response.json()["detail"]


@requires_db
async def test_a_failed_attempt_does_not_burn_the_nonce(api):
    message = await api.siwe_message(2)
    bad = await api.http.post("/api/v1/auth/verify", json={"message": message, "signature": sign(message, 3)})
    assert bad.status_code == 401
    good = await api.http.post("/api/v1/auth/verify", json={"message": message, "signature": sign(message, 2)})
    assert good.status_code == 200


@requires_db
async def test_protected_routes_require_a_valid_bearer_token(api):
    for url in ("/api/v1/users/me", "/api/v1/agreements", "/api/v1/disputes"):
        missing = await api.http.get(url)
        assert missing.status_code == 401 and missing.headers["www-authenticate"] == "Bearer"
        garbage = await api.http.get(url, headers={"Authorization": "Bearer not-a-jwt"})
        assert garbage.status_code == 401
    basic = await api.http.get("/api/v1/users/me", headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert basic.status_code == 401


@requires_db
async def test_logout_revokes_the_token(api):
    headers = await api.headers(2)
    assert (await api.http.get("/api/v1/users/me", headers=headers)).status_code == 200
    assert (await api.http.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    after = await api.http.get("/api/v1/users/me", headers=headers)
    assert after.status_code == 401 and "revoked" in after.json()["detail"]


@requires_db
async def test_profile_update_and_public_lookup(api):
    response = await api.http.patch("/api/v1/users/me", headers=await api.headers(2),
                                    json={"username": "alice_dev", "email": "alice@example.com"})
    assert response.status_code == 200 and response.json()["username"] == "alice_dev"
    assert response.json()["email"] == "alice@example.com"

    public = await api.get(f"/api/v1/users/{address(2).lower()}", as_=3)
    card = public.json()
    assert public.status_code == 200 and card["wallet_address"] == address(2) and card["username"] == "alice_dev"
    assert "email" not in card and card["name"] == "alice_dev"

    cleared = await api.http.patch("/api/v1/users/me", headers=await api.headers(2), json={"email": None})
    assert cleared.json()["email"] is None and cleared.json()["username"] == "alice_dev"

    bad = await api.http.patch("/api/v1/users/me", headers=await api.headers(2), json={"username": "a b"})
    assert bad.status_code == 422
    unknown = await api.get(f"/api/v1/users/{address(5)}", as_=3)
    assert unknown.status_code == 404