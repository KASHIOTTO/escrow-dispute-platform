"""Dispute read APIs, spec endpoint 2 (evidence submission) and spec endpoint 3 (juror dashboard)."""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.api.disputes import get_json_pinner
from app.db.models import DisputeEvidence, JurorDraw, User
from app.main import app
from tests.conftest import SAMPLE_CID, requires_db
from tests.helpers import CHAIN_ID, COURT, address

pytestmark = requires_db

CLIENT, CONTRACTOR, JUROR_A, JUROR_B, STRANGER = 0, 1, 2, 3, 4
FILE_CID = "QmYwAPJzv5CZsnA625s3X2nemtYgPpHdWEz79ojWnPbdG1"
JSON_CID = "QmT78zSuBmuS4z925WZfrqQ1qHaJ56DQaTfyMUF7F8ff5o"
EVIDENCE = {
    "evidence_title": "Git Commit Log Verification",
    "evidence_summary": "Repository commit timestamps prove work was delivered past the agreed deadline.",
    "file_cid": FILE_CID,
}


class JsonPinner:
    def __init__(self):
        self.calls = []

    async def __call__(self, json_data, *, name=None, client=None):
        self.calls.append({"json": json_data, "name": name})
        return JSON_CID


@pytest.fixture
def json_pinner():
    pinner = JsonPinner()
    app.dependency_overrides[get_json_pinner] = lambda: pinner
    yield pinner
    app.dependency_overrides.pop(get_json_pinner, None)


async def _dispute(api, **kwargs):
    await api.agreement(1, CLIENT, CONTRACTOR, milestones=[{"index": 1, "state": "DISPUTED", "cid": SAMPLE_CID}])
    params = dict(onchain_dispute_id=42, state="COMMIT", jurors={JUROR_A: 2, JUROR_B: 1})
    params.update(kwargs)
    return await api.dispute(1, 1, **params)


# ------------------------------------------------------------------------------------------- spec endpoint 2
async def test_party_submits_evidence_spec_contract(api, json_pinner):
    dispute_id = await _dispute(api)
    before = datetime.now(timezone.utc)
    response = await api.post(f"/api/v1/disputes/{dispute_id}/evidence", as_=CLIENT, json=EVIDENCE)
    assert response.status_code == 200, response.text  # spec: 200 OK
    body = response.json()
    assert {"evidence_id", "dispute_id", "ipfs_evidence_url", "timestamp"} <= set(body)
    assert body["dispute_id"] == str(dispute_id)
    assert body["ipfs_evidence_url"] == f"ipfs://{FILE_CID}"
    assert body["erc1497_evidence_url"] == f"ipfs://{JSON_CID}"
    assert datetime.fromisoformat(body["timestamp"]) >= before - timedelta(seconds=1)

    # ERC-1497 document pinned for jurors' tooling.
    assert json_pinner.calls[0]["json"] == {"name": EVIDENCE["evidence_title"],
                                            "description": EVIDENCE["evidence_summary"],
                                            "fileURI": f"/ipfs/{FILE_CID}"}
    async with api.factory() as session:
        row = (await session.execute(select(DisputeEvidence))).scalar_one()
        submitter = await session.get(User, row.submitter_id)
    assert str(row.id) == body["evidence_id"] and row.ipfs_hash == FILE_CID and row.evidence_json_cid == JSON_CID
    assert submitter.wallet_address == address(CLIENT)


async def test_contractor_can_also_submit_and_cidv1_is_accepted(api, json_pinner):
    dispute_id = await _dispute(api)
    cidv1 = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
    response = await api.post(f"/api/v1/disputes/{dispute_id}/evidence", as_=CONTRACTOR,
                              json={**EVIDENCE, "file_cid": cidv1})
    assert response.status_code == 200 and response.json()["ipfs_evidence_url"] == f"ipfs://{cidv1}"


async def test_jurors_and_strangers_cannot_submit_evidence(api, json_pinner):
    dispute_id = await _dispute(api)
    for who in (JUROR_A, STRANGER):
        response = await api.post(f"/api/v1/disputes/{dispute_id}/evidence", as_=who, json=EVIDENCE)
        assert response.status_code == 403, response.text
    assert json_pinner.calls == []


async def test_evidence_validation_unknown_dispute_and_resolved_dispute(api, json_pinner):
    dispute_id = await _dispute(api)
    url = f"/api/v1/disputes/{dispute_id}/evidence"
    for bad in ({**EVIDENCE, "file_cid": "not-a-cid"}, {**EVIDENCE, "evidence_title": "  "},
                {k: v for k, v in EVIDENCE.items() if k != "evidence_summary"}):
        assert (await api.post(url, as_=CLIENT, json=bad)).status_code == 422
    assert (await api.post(f"/api/v1/disputes/{uuid4()}/evidence", as_=CLIENT, json=EVIDENCE)).status_code == 404
    assert (await api.http.post(url, json=EVIDENCE)).status_code == 401

    async with api.factory() as session, session.begin():
        from app.db.models import Dispute
        await session.execute(update(Dispute).values(state="RESOLVED", winning_ruling=2))
    closed = await api.post(url, as_=CLIENT, json=EVIDENCE)
    assert closed.status_code == 409 and json_pinner.calls == []


async def test_evidence_list_is_visible_to_parties_and_jurors_only(api, json_pinner):
    dispute_id = await _dispute(api)
    url = f"/api/v1/disputes/{dispute_id}/evidence"
    await api.post(url, as_=CLIENT, json=EVIDENCE)
    await api.post(url, as_=CONTRACTOR, json={**EVIDENCE, "evidence_title": "Delivery receipt"})
    for who in (CLIENT, CONTRACTOR, JUROR_B):
        listed = await api.get(url, as_=who)
        assert listed.status_code == 200
        assert [(e["title"], e["submitter_role"]) for e in listed.json()] == [
            ("Git Commit Log Verification", "client"), ("Delivery receipt", "contractor")]
        assert listed.json()[0]["submitted_by"] == address(CLIENT)
    assert (await api.get(url, as_=STRANGER)).status_code == 403


# --------------------------------------------------------------------------------------------- dispute page
async def test_dispute_detail_rounds_and_juror_progress(api, json_pinner):
    dispute_id = await _dispute(api, current_round=2)
    async with api.factory() as session, session.begin():
        juror_a = (await session.execute(select(User).where(User.wallet_address == address(JUROR_A)))).scalar_one()
        await session.execute(update(JurorDraw).where(JurorDraw.juror_id == juror_a.id, JurorDraw.round_index == 0)
                              .values(committed_at=datetime.now(timezone.utc), revealed_at=datetime.now(timezone.utc),
                                      vote_choice=2))
        await session.execute(update(JurorDraw).where(JurorDraw.juror_id == juror_a.id, JurorDraw.round_index == 1)
                              .values(committed_at=datetime.now(timezone.utc)))
    await api.post(f"/api/v1/disputes/{dispute_id}/evidence", as_=CLIENT, json=EVIDENCE)

    response = await api.get(f"/api/v1/disputes/{dispute_id}", as_=JUROR_B)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["viewer_role"] == "juror" and body["court_name"] == "General Court"
    assert body["arbitrator_dispute_id"] == 42 and body["arbitrator_address"] == COURT
    assert body["deliverable_cid"] == SAMPLE_CID and body["evidence_count"] == 1
    assert body["client"]["wallet_address"] == address(CLIENT) and body["current_round"] == 2
    round0, round1 = body["rounds"]
    assert round0["appealed"] is True and round1["appealed"] is False
    assert (round0["votes_committed"], round0["votes_revealed"]) == (2, 2)
    assert (round1["votes_committed"], round1["votes_revealed"]) == (2, 0)
    juror_a_round1 = next(j for j in round1["jurors"] if j["juror"] == address(JUROR_A))
    assert juror_a_round1["committed"] and juror_a_round1["vote_choice"] is None  # hidden until revealed
    juror_a_round0 = next(j for j in round0["jurors"] if j["juror"] == address(JUROR_A))
    assert juror_a_round0["vote_choice"] == 2

    assert (await api.get(f"/api/v1/disputes/{dispute_id}/rounds", as_=CLIENT)).json() == body["rounds"]
    assert (await api.get(f"/api/v1/disputes/{dispute_id}", as_=STRANGER)).status_code == 403
    assert (await api.get(f"/api/v1/disputes/{uuid4()}", as_=CLIENT)).status_code == 404


async def test_dispute_list_by_role(api):
    await _dispute(api)
    as_party = (await api.get("/api/v1/disputes", as_=CLIENT)).json()
    assert as_party["total"] == 1 and as_party["items"][0]["viewer_role"] == "client"
    assert as_party["items"][0]["amount_wei"] == str(10**18)
    as_juror = (await api.get("/api/v1/disputes", as_=JUROR_A, params={"role": "juror"})).json()
    assert as_juror["total"] == 1 and as_juror["items"][0]["viewer_role"] == "juror"
    assert (await api.get("/api/v1/disputes", as_=JUROR_A, params={"role": "party"})).json()["total"] == 0
    assert (await api.get("/api/v1/disputes", as_=STRANGER)).json()["total"] == 0


# ------------------------------------------------------------------------------------------- spec endpoint 3
async def test_juror_dashboard_spec_contract(api):
    dispute_id = await _dispute(api)
    response = await api.get(f"/api/v1/juror/{address(JUROR_A)}/disputes", as_=JUROR_A)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wallet_address"] == address(JUROR_A)
    (item,) = body["active_drawn_disputes"]
    spec_fields = {"dispute_id", "court_name", "current_phase", "commit_deadline", "reveal_deadline",
                   "drawn_votes_count"}
    assert spec_fields <= set(item)
    assert item["dispute_id"] == 42 and item["court_name"] == "General Court"
    assert item["current_phase"] == "COMMIT" and item["drawn_votes_count"] == 2
    assert item["dispute_uuid"] == str(dispute_id) and item["has_committed"] is False
    assert body["past_disputes"] == []


async def test_juror_dashboard_separates_history_and_is_private(api, monkeypatch):
    monkeypatch.setenv("COURT_NAMES", "0:Software Development Subcourt")
    await _dispute(api, current_round=2)  # jurors drawn in rounds 0 and 1
    body = (await api.get(f"/api/v1/juror/{address(JUROR_B).lower()}/disputes", as_=JUROR_B)).json()
    assert [d["round_index"] for d in body["active_drawn_disputes"]] == [1]
    assert [d["round_index"] for d in body["past_disputes"]] == [0]
    assert body["active_drawn_disputes"][0]["court_name"] == "Software Development Subcourt"

    other = await api.get(f"/api/v1/juror/{address(JUROR_A)}/disputes", as_=JUROR_B)
    assert other.status_code == 403
    assert (await api.get("/api/v1/juror/0x1234/disputes", as_=JUROR_B)).status_code == 422
    empty = (await api.get(f"/api/v1/juror/{address(STRANGER)}/disputes", as_=STRANGER)).json()
    assert empty["active_drawn_disputes"] == [] and empty["past_disputes"] == []


async def test_resolved_disputes_move_to_history(api):
    await _dispute(api, state="RESOLVED", winning_ruling=1)
    body = (await api.get(f"/api/v1/juror/{address(JUROR_A)}/disputes", as_=JUROR_A)).json()
    assert body["active_drawn_disputes"] == [] and len(body["past_disputes"]) == 1
    assert json.loads(json.dumps(body))["past_disputes"][0]["current_phase"] == "RESOLVED"