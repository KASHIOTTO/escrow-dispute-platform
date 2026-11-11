"""Agreement read APIs: dashboard list, agreement page (timeline + deliverables), access control."""
from uuid import uuid4

from app.core.ids import agreement_uuid, milestone_uuid
from tests.conftest import SAMPLE_CID, requires_db
from tests.helpers import CHAIN_ID, COURT, ESCROW, address

pytestmark = requires_db

CLIENT, CONTRACTOR, OTHER_CONTRACTOR, JUROR, STRANGER = 0, 1, 2, 3, 4
OTHER_CID = "QmYwAPJzv5CZsnA625s3X2nemtYgPpHdWEz79ojWnPbdG1"


async def _seed(api):
    """#1 client->contractor (2 milestones, one disputed), #2 client->other (completed), #3 other->client."""
    await api.agreement(1, CLIENT, CONTRACTOR, milestones=[
        {"index": 1, "state": "SUBMITTED", "cid": SAMPLE_CID, "amount": 10**18},
        {"index": 2, "state": "DISPUTED", "cid": OTHER_CID, "amount": 2 * 10**18},
    ])
    await api.agreement(2, CLIENT, OTHER_CONTRACTOR, milestones=[{"index": 1, "state": "APPROVED", "cid": SAMPLE_CID}])
    await api.agreement(3, OTHER_CONTRACTOR, CLIENT, milestones=[])
    await api.submission(1, 1, CONTRACTOR, OTHER_CID, title="Draft")       # superseded upload
    await api.submission(1, 1, CONTRACTOR, SAMPLE_CID, title="Final build")  # the one anchored on-chain
    await api.dispute(1, 2, onchain_dispute_id=7, state="COMMIT", jurors={JUROR: 2})
    a1, m1 = agreement_uuid(CHAIN_ID, ESCROW, 1), milestone_uuid(CHAIN_ID, ESCROW, 1, 1)
    await api.event("AgreementCreated", 10, agreement_id=a1, payload={"agreementId": 1})
    await api.event("MilestoneFunded", 11, agreement_id=a1, milestone_id=m1, payload={"amount": "1000000000000000000"})
    await api.event("MilestoneSubmitted", 12, agreement_id=a1, milestone_id=m1)


async def test_dashboard_lists_the_callers_agreements_with_roles_and_rollups(api):
    await _seed(api)
    response = await api.get("/api/v1/agreements", as_=CLIENT)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    by_id = {item["onchain_agreement_id"]: item for item in body["items"]}
    assert [item["onchain_agreement_id"] for item in body["items"]] == [3, 2, 1]  # newest first
    assert by_id[1]["role"] == "client" and by_id[3]["role"] == "contractor"
    assert by_id[1]["status"] == "IN_DISPUTE" and by_id[2]["status"] == "COMPLETED" and by_id[3]["status"] == "CREATED"
    assert by_id[1]["total_amount_wei"] == str(3 * 10**18)
    assert by_id[1]["milestone_states"] == {"SUBMITTED": 1, "DISPUTED": 1}
    assert by_id[1]["next_deadline"] is not None and by_id[2]["next_deadline"] is None
    assert by_id[1]["contractor"]["wallet_address"] == address(CONTRACTOR)
    assert by_id[1]["contractor"]["username"] is None


async def test_dashboard_filters_and_paginates(api):
    await _seed(api)
    as_contractor = (await api.get("/api/v1/agreements", as_=CLIENT, params={"role": "contractor"})).json()
    assert [i["onchain_agreement_id"] for i in as_contractor["items"]] == [3]
    as_client = (await api.get("/api/v1/agreements", as_=CLIENT, params={"role": "client"})).json()
    assert as_client["total"] == 2
    page = (await api.get("/api/v1/agreements", as_=CLIENT, params={"limit": 1, "offset": 1})).json()
    assert page["total"] == 3 and [i["onchain_agreement_id"] for i in page["items"]] == [2]
    disputed = (await api.get("/api/v1/agreements", as_=CLIENT, params={"status": "IN_DISPUTE"})).json()
    assert disputed["total"] == 1 and disputed["items"][0]["onchain_agreement_id"] == 1
    assert (await api.get("/api/v1/agreements", as_=CLIENT, params={"limit": 0})).status_code == 422
    assert (await api.get("/api/v1/agreements", as_=STRANGER)).json() == {"items": [], "total": 0, "limit": 20,
                                                                          "offset": 0}


async def test_agreement_page_has_the_milestone_timeline_and_deliverables(api):
    await _seed(api)
    url = f"/api/v1/agreements/{agreement_uuid(CHAIN_ID, ESCROW, 1)}"
    response = await api.get(url, as_=CONTRACTOR)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "contractor" and body["arbitrator_address"] == COURT
    assert [e["event"] for e in body["timeline"]] == ["AgreementCreated"]
    first, second = body["milestones"]
    assert first["submission_ipfs_url"] == f"ipfs://{SAMPLE_CID}"
    assert [e["event"] for e in first["timeline"]] == ["MilestoneFunded", "MilestoneSubmitted"]
    assert first["timeline"][0]["data"] == {"amount": "1000000000000000000"}
    assert [(d["title"], d["anchored_on_chain"]) for d in first["deliverables"]] == [("Draft", False),
                                                                                     ("Final build", True)]
    assert first["deliverables"][1]["submitted_by"] == address(CONTRACTOR)
    assert first["dispute"] is None
    assert second["dispute"]["arbitrator_dispute_id"] == 7 and second["dispute"]["state"] == "COMMIT"


async def test_agreement_access_control(api):
    await _seed(api)
    url = f"/api/v1/agreements/{agreement_uuid(CHAIN_ID, ESCROW, 1)}"
    assert (await api.get(url, as_=CLIENT)).json()["role"] == "client"
    juror_view = await api.get(url, as_=JUROR)  # drawn in the dispute on milestone 2: may review the deliverables
    assert juror_view.status_code == 200 and juror_view.json()["role"] == "juror"
    assert (await api.get(url, as_=STRANGER)).status_code == 403
    assert (await api.get(f"/api/v1/agreements/{uuid4()}", as_=CLIENT)).status_code == 404
    # A juror of agreement #1 has no business on agreement #2.
    assert (await api.get(f"/api/v1/agreements/{agreement_uuid(CHAIN_ID, ESCROW, 2)}", as_=JUROR)).status_code == 403


async def test_single_milestone_endpoint(api):
    await _seed(api)
    a1 = agreement_uuid(CHAIN_ID, ESCROW, 1)
    url = f"/api/v1/agreements/{a1}/milestones/{milestone_uuid(CHAIN_ID, ESCROW, 1, 1)}"
    response = await api.get(url, as_=CLIENT)
    assert response.status_code == 200
    assert response.json()["milestone_index"] == 1 and len(response.json()["timeline"]) == 2
    missing = f"/api/v1/agreements/{a1}/milestones/{milestone_uuid(CHAIN_ID, ESCROW, 2, 1)}"
    assert (await api.get(missing, as_=CLIENT)).status_code == 404
    assert (await api.get(url, as_=STRANGER)).status_code == 403