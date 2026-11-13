"""Marketplace APIs: profiles, password login, listings, search, favourites, orders, chat, notifications."""
import pytest

from app.api.orders import get_meta_pinner
from app.main import app
from app.services.orders import order_id_from_ref, order_ref
from tests.conftest import requires_db
from tests.helpers import address

pytestmark = requires_db

CLIENT, SELLER, OTHER = 0, 1, 2
ETH = 10**18
LISTING = {
    "title": "I will design a minimalist logo", "category_slug": "graphics-design", "subcategory_slug": "logo-design",
    "description": "A simple, distinctive mark delivered as vector files.", "tags": ["Logo", "logo", "Vector "],
    "packages": [
        {"tier": "standard", "name": "Standard", "price_wei": str(2 * ETH), "delivery_days": 5},
        {"tier": "basic", "name": "Basic", "price_wei": str(ETH), "delivery_days": 3, "features": ["1 concept"]},
    ],
    "faqs": [{"question": "Revisions?", "answer": "Two."}],
}


async def call(api, method, url, as_=None, expect=None, **kwargs):
    headers = await api.headers(as_) if as_ is not None else {}
    response = await api.http.request(method, url, headers=headers, **kwargs)
    if expect is not None:
        assert response.status_code == expect, (method, url, response.status_code, response.text)
    else:
        assert response.status_code < 300, (method, url, response.status_code, response.text)
    return response.json() if response.content else None


@pytest.fixture
async def market(api):
    async def pin(json_data, *, name=None, client=None):
        return "QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG"

    app.dependency_overrides[get_meta_pinner] = lambda: pin
    await call(api, "PATCH", "/api/v1/users/me", SELLER, json={
        "username": "lena", "display_name": "Lena Brandt", "headline": "Logo designer", "country": "Germany",
        "skills": ["Logo design", "Logo design", " Figma "], "languages": [{"language": "German", "level": "Native"}],
        "education": [{"school": "Bauhaus", "degree": "BA", "year": 2014}], "website": "https://lena.example"})
    await call(api, "PATCH", "/api/v1/users/me", CLIENT, json={"username": "maya"})
    listing = await call(api, "POST", "/api/v1/services", SELLER, json=LISTING, expect=201)
    return api, listing


async def test_profile_fields_uniqueness_and_public_profile(market):
    api, listing = market
    me = await call(api, "GET", "/api/v1/users/me", SELLER)
    assert me["skills"] == ["Logo design", "Figma"] and me["onboarded"] is True and me["is_seller"] is True
    assert (await call(api, "PATCH", "/api/v1/users/me", OTHER, json={"username": "LENA"}, expect=409))
    await call(api, "PATCH", "/api/v1/users/me", OTHER, json={"website": "ftp://x"}, expect=422)
    await call(api, "PATCH", "/api/v1/users/me", OTHER, json={"languages": [{"language": "X", "level": "Wizard"}]},
               expect=422)
    profile = await call(api, "GET", "/api/v1/profiles/Lena")  # public, case-insensitive
    assert profile["name"] == "Lena Brandt" and profile["services"][0]["id"] == listing["id"]
    assert "email" not in profile and profile["stats"]["rating"] is None
    assert (await call(api, "GET", f"/api/v1/profiles/{address(SELLER)}"))["username"] == "lena"
    await call(api, "GET", "/api/v1/profiles/nobody", expect=404)


async def test_password_login_and_throttling(market):
    api, _ = market
    await call(api, "POST", "/api/v1/auth/password", SELLER, json={"new_password": "short"}, expect=422)
    await call(api, "POST", "/api/v1/auth/password", SELLER, json={"new_password": "correct horse"}, expect=204)
    await call(api, "POST", "/api/v1/auth/password", SELLER, json={"new_password": "another one"}, expect=403)
    for identifier in ("lena", "LENA"):
        session = await call(api, "POST", "/api/v1/auth/login", json={"identifier": identifier,
                                                                     "password": "correct horse"})
        assert session["address"] == address(SELLER)
        me = await api.http.get("/api/v1/users/me", headers={"Authorization": f"Bearer {session['access_token']}"})
        assert me.json()["has_password"] is True
    for _ in range(10):
        await call(api, "POST", "/api/v1/auth/login", json={"identifier": "maya", "password": "wrong-pass"}, expect=401)
    await call(api, "POST", "/api/v1/auth/login", json={"identifier": "maya", "password": "wrong-pass"}, expect=429)
    assert (await call(api, "GET", "/api/v1/auth/demo-accounts"))["enabled"] is False


async def test_listing_validation_search_filters_and_favourites(market):
    api, listing = market
    assert listing["min_price_wei"] == str(ETH) and listing["min_delivery_days"] == 3 and listing["tags"] == ["logo", "vector"]
    for patch in ({"category_slug": "nope"}, {"subcategory_slug": "seo"}, {"images": ["not a cid!"]},
                  {"packages": [LISTING["packages"][0]]}, {"packages": [LISTING["packages"][1]] * 2}):
        await call(api, "POST", "/api/v1/services", SELLER, json={**LISTING, **patch}, expect=422)
    await call(api, "POST", "/api/v1/services", OTHER, json=LISTING, expect=409)  # no username yet
    await call(api, "POST", "/api/v1/services", SELLER, json={
        **LISTING, "title": "I will write Solidity contracts", "category_slug": "programming-tech",
        "subcategory_slug": "smart-contracts-web3", "tags": ["solidity"],
        "packages": [{"tier": "basic", "name": "Basic", "price_wei": str(5 * ETH), "delivery_days": 10}]}, expect=201)

    async def search(query):
        return [i["title"] for i in (await call(api, "GET", f"/api/v1/services?{query}"))["items"]]

    assert len(await search("")) == 2
    assert await search("q=logo") == ["I will design a minimalist logo"]
    assert await search("q=lena solidity") == ["I will write Solidity contracts"]
    assert await search("category=programming-tech") == ["I will write Solidity contracts"]
    assert await search(f"max_price_wei={2 * ETH}") == ["I will design a minimalist logo"]
    assert await search("max_days=5&seller=lena") == ["I will design a minimalist logo"]
    assert (await search("sort=price_desc"))[0] == "I will write Solidity contracts"
    assert await search("q=zzz") == []
    categories = {c["slug"]: c for c in await call(api, "GET", "/api/v1/categories")}
    assert categories["graphics-design"]["service_count"] == 1 and categories["graphics-design"]["court"]["key"] == "design"
    assert len(categories) == 12

    url = f"/api/v1/services/{listing['id']}"
    detail = await call(api, "GET", url)
    assert detail["packages"][0]["tier"] == "basic" and detail["court"]["key"] == "design" and not detail["is_owner"]
    await call(api, "PUT", f"{url}/favorite", CLIENT, expect=204)
    await call(api, "PUT", f"{url}/favorite", CLIENT, expect=204)  # idempotent
    assert [s["id"] for s in await call(api, "GET", "/api/v1/favorites", CLIENT)] == [listing["id"]]
    assert (await call(api, "GET", url, CLIENT))["is_favorite"] is True
    await call(api, "DELETE", f"{url}/favorite", CLIENT, expect=204)
    assert await call(api, "GET", "/api/v1/favorites", CLIENT) == []

    await call(api, "PUT", url, CLIENT, json=LISTING, expect=403)
    paused = await call(api, "PUT", url, SELLER, json={**LISTING, "status": "PAUSED"})
    assert paused["status"] == "PAUSED"
    await call(api, "GET", url, CLIENT, expect=404)  # hidden from everyone but the seller
    assert (await call(api, "GET", url, SELLER))["is_owner"] is True
    assert len(await call(api, "GET", "/api/v1/services/mine", SELLER)) == 2
    await call(api, "DELETE", url, CLIENT, expect=403)
    await call(api, "DELETE", url, SELLER, expect=204)
    await call(api, "GET", url, SELLER, expect=404)


async def test_order_request_negotiation_and_milestones(market):
    api, listing = market
    body = {"service_id": listing["id"], "package_tier": "basic", "requirements": "A bakery logo"}
    await call(api, "POST", "/api/v1/orders", SELLER, json=body, expect=409)  # own listing
    await call(api, "POST", "/api/v1/orders", CLIENT, json={**body, "package_tier": "premium"}, expect=422)
    order = await call(api, "POST", "/api/v1/orders", CLIENT, json=body, expect=201)
    url = f"/api/v1/orders/{order['id']}"
    assert order["status"] == "REQUESTED" and order["role"] == "client" and order["totals"]["total_wei"] == str(ETH)
    assert order["milestones"][0]["title"] == "Basic package" and order["court"]["key"] == "design"
    assert order_id_from_ref(bytes.fromhex(order["order_ref"][2:])).hex == order["id"].replace("-", "")
    assert order_id_from_ref(b"\\x01" * 32) is None and order_ref(order_id_from_ref(bytes.fromhex(order["order_ref"][2:]))) == order["order_ref"]

    await call(api, "GET", url, OTHER, expect=403)
    await call(api, "POST", f"{url}/accept", CLIENT, expect=403)   # the sender waits
    await call(api, "POST", f"{url}/decline", CLIENT, json={}, expect=403)
    await call(api, "POST", f"{url}/cancel", SELLER, json={}, expect=403)
    await call(api, "POST", f"{url}/milestones", CLIENT, json={"title": "Extra", "amount_wei": "5", "delivery_days": 1},
               expect=409)  # not accepted yet
    accepted = await call(api, "POST", f"{url}/accept", SELLER)
    assert accepted["status"] == "ACCEPTED" and accepted["meta_evidence_cid"].startswith("Qm")
    await call(api, "POST", f"{url}/accept", SELLER, expect=409)

    proposed = await call(api, "POST", f"{url}/milestones", SELLER, expect=201,
                          json={"title": "Business card", "amount_wei": str(ETH // 2), "delivery_days": 2})
    extra = proposed["milestones"][1]
    assert extra["state"] == "PROPOSED" and extra["position"] == 2 and extra["proposed_by"] == address(SELLER)
    await call(api, "POST", f"{url}/milestones/{extra['id']}/accept", SELLER, expect=403)
    await call(api, "POST", f"{url}/milestones/{extra['id']}/withdraw", CLIENT, expect=403)
    agreed = await call(api, "POST", f"{url}/milestones/{extra['id']}/accept", CLIENT)
    assert agreed["milestones"][1]["state"] == "AGREED" and agreed["totals"]["total_wei"] == str(ETH + ETH // 2)
    await call(api, "POST", f"{url}/milestones/{extra['id']}/accept", CLIENT, expect=409)
    dropped = await call(api, "POST", f"{url}/milestones/{extra['id']}/withdraw", CLIENT)
    assert dropped["milestones"][1]["state"] == "WITHDRAWN"
    await call(api, "POST", f"{url}/milestones/{dropped['milestones'][0]['id']}/withdraw", CLIENT, expect=409)
    third = (await call(api, "POST", f"{url}/milestones", CLIENT, expect=201,
                        json={"title": "Favicon", "amount_wei": "1000", "delivery_days": 1}))["milestones"][2]
    declined = await call(api, "POST", f"{url}/milestones/{third['id']}/decline", SELLER)
    assert declined["milestones"][2]["state"] == "DECLINED"
    await call(api, "POST", f"{url}/revision", CLIENT, json={"milestone_position": 1, "message": "x"}, expect=409)
    await call(api, "POST", f"{url}/reviews", CLIENT, json={"rating": 5}, expect=409)

    listed = await call(api, "GET", "/api/v1/orders?state=pending&role=client", CLIENT)
    assert [o["id"] for o in listed["items"]] == [order["id"]] and listed["items"][0]["awaiting_funding"] is True
    assert (await call(api, "GET", "/api/v1/orders?role=contractor", CLIENT))["total"] == 0
    board = await call(api, "GET", "/api/v1/dashboard", CLIENT)
    assert board["as_client"]["orders_pending"] == 1 and board["todo"][0]["action"] == "fund"

    cancelled = await call(api, "POST", f"{url}/cancel", SELLER, json={"reason": "Fully booked"})
    assert cancelled["status"] == "CANCELLED" and cancelled["close_reason"] == "Fully booked"
    events = [e["event"] for e in cancelled["timeline"]]
    assert events[:2] == ["requested", "accepted"] and events[-1] == "cancelled"

    second = await call(api, "POST", "/api/v1/orders", CLIENT, json=body, expect=201)
    declined_order = await call(api, "POST", f"/api/v1/orders/{second['id']}/decline", SELLER, json={"reason": "No"})
    assert declined_order["status"] == "DECLINED"
    third_order = await call(api, "POST", "/api/v1/orders", CLIENT, json={**body, "milestones": [
        {"title": "Sketches", "amount_wei": "100", "delivery_days": 1},
        {"title": "Final", "amount_wei": "200", "delivery_days": 2}]}, expect=201)
    assert [m["title"] for m in third_order["milestones"]] == ["Sketches", "Final"]
    withdrawn = await call(api, "POST", f"/api/v1/orders/{third_order['id']}/cancel", CLIENT, json={})
    assert withdrawn["status"] == "CANCELLED"
    await call(api, "GET", "/api/v1/orders/00000000-0000-0000-0000-000000000000", CLIENT, expect=404)


async def test_custom_offer_chat_and_notifications(market):
    api, listing = market
    offer = {"client": "maya", "title": "Logo plus stationery", "description": "As discussed.",
             "service_id": listing["id"], "milestones": [{"title": "Logo", "amount_wei": str(ETH), "delivery_days": 3}]}
    await call(api, "POST", "/api/v1/orders/offers", SELLER, json={**offer, "client": "lena"}, expect=409)
    await call(api, "POST", "/api/v1/orders/offers", SELLER, json={**offer, "client": "ghost"}, expect=404)
    await call(api, "POST", "/api/v1/orders/offers", CLIENT, json={**offer, "client": "lena"}, expect=404)  # not theirs
    order = await call(api, "POST", "/api/v1/orders/offers", SELLER, json=offer, expect=201)
    assert order["status"] == "OFFERED" and order["initiated_by"] == "contractor" and order["role"] == "contractor"

    inbox = await call(api, "GET", "/api/v1/conversations", CLIENT)
    kinds = {c["kind"]: c for c in inbox}
    assert set(kinds) == {"direct", "order"} and kinds["direct"]["unread"] == 1
    assert kinds["direct"]["last_message"]["kind"] == "offer" and kinds["order"]["order"]["status"] == "OFFERED"
    direct = kinds["direct"]["id"]
    messages = (await call(api, "GET", f"/api/v1/conversations/{direct}/messages", CLIENT))["items"]
    assert messages[0]["data"]["order_id"] == order["id"] and messages[0]["sender"]["username"] == "lena"

    await call(api, "POST", f"/api/v1/conversations/{direct}/messages", CLIENT, json={"body": "  "}, expect=422)
    await call(api, "POST", f"/api/v1/conversations/{direct}/messages", OTHER, json={"body": "hi"}, expect=403)
    await call(api, "GET", f"/api/v1/conversations/{direct}", OTHER, expect=403)
    sent = await call(api, "POST", f"/api/v1/conversations/{direct}/messages", CLIENT, expect=201, json={
        "body": "Looks good", "attachments": [{"cid": "QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG",
                                               "filename": "brief.pdf"}]})
    assert sent["attachments"][0]["filename"] == "brief.pdf"
    await call(api, "POST", f"/api/v1/conversations/{direct}/messages", CLIENT, json={"body": "One more thing"},
               expect=201)
    summary = await call(api, "GET", "/api/v1/me/summary", SELLER)
    assert summary["unread_messages"] == 2 and summary["open_orders"] == 1
    seller_notes = await call(api, "GET", "/api/v1/notifications", SELLER)
    message_notes = [n for n in seller_notes["items"] if n["type"] == "message"]
    assert len(message_notes) == 1 and message_notes[0]["body"] == "One more thing"  # one per thread, refreshed
    await call(api, "POST", f"/api/v1/conversations/{direct}/read", SELLER, expect=204)
    assert (await call(api, "GET", "/api/v1/me/summary", SELLER))["unread_messages"] == 0
    page = await call(api, "GET", f"/api/v1/conversations/{direct}/messages?limit=1", SELLER)
    assert page["has_more"] is True and page["items"][0]["body"] == "One more thing"

    started = await call(api, "POST", "/api/v1/conversations", OTHER, json={
        "recipient": address(SELLER), "service_id": listing["id"], "message": {"body": "Are you available?"}})
    assert started["kind"] == "direct" and started["service"]["id"] == listing["id"]
    again = await call(api, "POST", "/api/v1/conversations", SELLER, json={"recipient": address(OTHER)})
    assert again["id"] == started["id"]
    await call(api, "POST", "/api/v1/conversations", OTHER, json={"recipient": address(OTHER)}, expect=409)
    await call(api, "POST", "/api/v1/conversations", OTHER, json={"recipient": "ghost"}, expect=404)

    notes = await call(api, "GET", "/api/v1/notifications?unread_only=true", CLIENT)
    assert notes["unread"] == 1 and notes["items"][0]["type"] == "offer_received"
    assert notes["items"][0]["link"] == f"/orders/{order['id']}"
    await call(api, "POST", "/api/v1/notifications/read", CLIENT, json={"ids": [notes["items"][0]["id"]]}, expect=204)
    assert (await call(api, "GET", "/api/v1/notifications", CLIENT))["unread"] == 0
    await call(api, "POST", "/api/v1/notifications/read", SELLER, json={}, expect=204)
    assert (await call(api, "GET", "/api/v1/notifications", SELLER))["unread"] == 0

    accepted = await call(api, "POST", f"/api/v1/orders/{order['id']}/accept", CLIENT)
    assert accepted["status"] == "ACCEPTED"


async def test_site_endpoints(market, monkeypatch):
    api, _ = market
    monkeypatch.setenv("RPC_URL", "http://127.0.0.1:1")  # no node: defaults are served
    from app.chain import reader

    reader.clear_cache()
    config = await call(api, "GET", "/api/v1/config")
    assert config["name"] == "Pact" and config["review_period_seconds"] == 259200 and len(config["courts"]) == 5
    courts = await call(api, "GET", "/api/v1/courts")
    assert courts[0]["parameters"] is None and {c["slug"] for c in courts[0]["categories"]} == {
        "graphics-design", "photography"}
    status = await call(api, "GET", "/api/v1/chain/status")
    assert status["head_block"] is None and status["indexed_block"] is None
    reader.clear_cache()
