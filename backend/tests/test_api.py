"""Spec endpoint 1 (deliverable submission): contract, validation, IPFS forwarding and authorization."""
import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import SubmissionResponse, get_ipfs_pinner
from app.core.ids import agreement_uuid, milestone_uuid
from app.db.models import MilestoneSubmission
from app.main import app
from tests.conftest import SAMPLE_CID, RecordingPinner, requires_db
from tests.helpers import CHAIN_ID, ESCROW, address

AGREEMENT_ID = str(agreement_uuid(CHAIN_ID, ESCROW, 1))
MILESTONE_ID = str(milestone_uuid(CHAIN_ID, ESCROW, 1, 1))
SUBMIT_URL = f"/api/v1/agreements/{AGREEMENT_ID}/milestones/{MILESTONE_ID}/submit"
FORM = {
    "submission_title": "Frontend Interface Implementation",
    "deliverable_description": "Completed responsive dashboard components with wallet integration.",
}
PDF_BYTES = b"%PDF-1.7\n\x00\x01\x02binary-deliverable\xff\xfe"
CLIENT, CONTRACTOR, STRANGER = 0, 1, 4


def _files(content: bytes = PDF_BYTES, name: str = "deliverable.pdf", content_type: str = "application/pdf"):
    return {"file": (name, content, content_type)}


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "escrow-backend"}


def test_submit_requires_authentication(client, fake_pinner):
    response = client.post(SUBMIT_URL, data=FORM, files=_files())
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert fake_pinner.calls == []


def test_openapi_documents_json_and_multipart_submission_contract(client):
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit"]["post"]
    content = operation["requestBody"]["content"]
    assert {"multipart/form-data", "application/json"} <= set(content)
    assert set(content["application/json"]["schema"]["required"]) == {"submission_title", "deliverable_description"}
    assert "ipfs_attachment_cid" in content["application/json"]["schema"]["properties"]
    assert operation["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/SubmissionResponse"
    )
    params = {p["name"]: p["schema"] for p in operation["parameters"]}
    assert params["agreement_id"]["format"] == "uuid"
    assert params["milestone_id"]["format"] == "uuid"
    required = set(schema["components"]["schemas"]["SubmissionResponse"]["required"])
    assert required == {"milestone_id", "status", "ipfs_metadata_url", "submitted_at"}
    assert "HTTPBearer" in schema["components"]["securitySchemes"]


def test_cors_allows_vite_frontend(client):
    response = client.options(
        SUBMIT_URL,
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


# ------------------------------------------------------------------------------------- DB-backed contract
@requires_db
async def test_submit_returns_201_and_records_the_deliverable(api, fake_pinner):
    await api.agreement()
    before = datetime.now(timezone.utc)
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())  

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"milestone_id", "status", "ipfs_metadata_url", "submitted_at"}
    parsed = SubmissionResponse.model_validate(body)
    assert str(parsed.milestone_id) == MILESTONE_ID
    assert parsed.status == "SUBMITTED"
    assert parsed.ipfs_metadata_url == f"ipfs://{SAMPLE_CID}"
    assert before - timedelta(seconds=1) <= parsed.submitted_at <= datetime.now(timezone.utc) + timedelta(seconds=1)

    async with api.factory() as session:
        row = (await session.execute(select(MilestoneSubmission))).scalar_one()
    assert (row.title, row.attachment_cid, row.original_filename) == (FORM["submission_title"], SAMPLE_CID,
                                                                       "deliverable.pdf")
    assert row.size_bytes == len(PDF_BYTES) and row.content_type == "application/pdf"
 

@requires_db
async def test_submit_forwards_binary_file_and_metadata_to_ipfs(api, fake_pinner):
    await api.agreement()
    await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())

    assert len(fake_pinner.calls) == 1
    call = fake_pinner.calls[0]
    assert call["content"] == PDF_BYTES  # bytes arrive unmodified
    assert call["filename"] == "deliverable.pdf"
    assert call["content_type"] == "application/pdf"
    assert call["name"] == FORM["submission_title"]
    assert call["metadata"]["agreement_id"] == AGREEMENT_ID
    assert call["metadata"]["milestone_id"] == MILESTONE_ID
    assert call["metadata"]["submission_title"] == FORM["submission_title"]
    assert call["metadata"]["deliverable_description"] == FORM["deliverable_description"]
    assert call["metadata"]["submitted_by"] == address(CONTRACTOR)


@requires_db
async def test_submit_accepts_the_spec_json_body_with_an_attachment_cid(api, fake_pinner):
    await api.agreement()
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, json={**FORM, "ipfs_attachment_cid": SAMPLE_CID})
    assert response.status_code == 201, response.text
    assert response.json()["ipfs_metadata_url"] == f"ipfs://{SAMPLE_CID}"
    assert fake_pinner.calls == []  # already pinned: nothing uploaded again


@requires_db
async def test_submit_accepts_multipart_with_an_attachment_cid(api, fake_pinner):
    await api.agreement()
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data={**FORM, "ipfs_attachment_cid": SAMPLE_CID})
    assert response.status_code == 201, response.text
    assert fake_pinner.calls == []


@requires_db
async def test_submit_validation_errors(api, fake_pinner):
    await api.agreement()
    cases = [
        ({"data": FORM}, "file"),                                                     # no file and no CID
        ({"files": _files()}, "submission_title"),                                    # missing fields
        ({"data": {**FORM, "submission_title": "   "}, "files": _files()}, "submission_title"),
        ({"data": {**FORM, "submission_title": "x" * 256}, "files": _files()}, "submission_title"),
        ({"json": {**FORM, "ipfs_attachment_cid": "bafy-not-v0"}}, "ipfs_attachment_cid"),
        ({"data": {**FORM, "ipfs_attachment_cid": SAMPLE_CID}, "files": _files()}, "ipfs_attachment_cid"),
        ({"json": ["not", "an", "object"]}, None),
        ({"content": b"{not json", "headers": {"content-type": "application/json"}}, None),
    ]
    for kwargs, field in cases:
        extra_headers = kwargs.pop("headers", {})
        response = await api.http.post(SUBMIT_URL, headers={**await api.headers(CONTRACTOR), **extra_headers}, **kwargs)
        assert response.status_code == 422, (kwargs, response.text)
        if field:
            assert any(err["loc"][-1] == field for err in response.json()["detail"]), response.json()
    assert fake_pinner.calls == []


@requires_db
async def test_submit_rejects_non_uuid_path_params(api, fake_pinner):
    response = await api.post("/api/v1/agreements/1/milestones/1/submit", as_=CONTRACTOR, data=FORM, files=_files())
    assert response.status_code == 422
    assert {err["loc"][-1] for err in response.json()["detail"]} == {"agreement_id", "milestone_id"}
    assert fake_pinner.calls == []


@requires_db
async def test_only_the_contractor_can_submit(api, fake_pinner):
    await api.agreement()
    for who in (CLIENT, STRANGER):
        response = await api.post(SUBMIT_URL, as_=who, data=FORM, files=_files())
        assert response.status_code == 403, response.text
    assert fake_pinner.calls == []


@requires_db
async def test_submit_requires_an_open_milestone(api, fake_pinner):
    await api.agreement(milestones=[{"index": 1, "state": "APPROVED", "cid": SAMPLE_CID}])
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())
    assert response.status_code == 409 and "APPROVED" in response.json()["detail"]


@requires_db
async def test_a_delivered_milestone_accepts_a_revised_deliverable(api, fake_pinner):
    await api.agreement(milestones=[{"index": 1, "state": "SUBMITTED", "cid": SAMPLE_CID}])
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())
    assert response.status_code == 201


@requires_db
async def test_submit_unknown_or_mismatched_milestone_is_404(api, fake_pinner):
    await api.agreement()
    await api.agreement(onchain_id=2)
    unknown = SUBMIT_URL.replace(MILESTONE_ID, str(milestone_uuid(CHAIN_ID, ESCROW, 1, 9)))
    assert (await api.post(unknown, as_=CONTRACTOR, data=FORM, files=_files())).status_code == 404
    other_agreement = f"/api/v1/agreements/{agreement_uuid(CHAIN_ID, ESCROW, 2)}/milestones/{MILESTONE_ID}/submit"
    response = await api.post(other_agreement, as_=CONTRACTOR, data=FORM, files=_files())
    assert response.status_code == 404 and "does not belong" in response.json()["detail"]
    missing_agreement = f"/api/v1/agreements/{agreement_uuid(CHAIN_ID, ESCROW, 7)}/milestones/{MILESTONE_ID}/submit"
    assert (await api.post(missing_agreement.replace(MILESTONE_ID, str(milestone_uuid(CHAIN_ID, ESCROW, 7, 1))),
                           as_=CONTRACTOR, data=FORM, files=_files())).status_code == 404


@requires_db
async def test_submit_waits_for_the_indexer_to_catch_up(api, fake_pinner, monkeypatch):
    """A contractor submitting seconds after funding: the row appears while the request waits."""
    monkeypatch.setenv("INDEXER_WAIT_SECONDS", "3")
    await api.user(CONTRACTOR)
    headers = await api.headers(CONTRACTOR)
    request = asyncio.create_task(api.http.post(SUBMIT_URL, headers=headers, data=FORM, files=_files()))
    await asyncio.sleep(0.6)
    assert not request.done()
    await api.agreement()  # the indexer commits the funded milestone
    response = await asyncio.wait_for(request, timeout=5)
    assert response.status_code == 201, response.text
 

@requires_db
async def test_submit_surfaces_ipfs_failure_as_502(api):
    await api.agreement()
    failing = RecordingPinner(error=HTTPException(status_code=502, detail="Pinata rejected the request (HTTP 401)"))
    app.dependency_overrides[get_ipfs_pinner] = lambda: failing
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())
    assert response.status_code == 502
    assert response.json() == {"detail": "Pinata rejected the request (HTTP 401)"}


@requires_db
async def test_submit_with_ipfs_mock_mode_end_to_end(api, monkeypatch, tmp_path):
    """No pinner override: exercises the real pin_file_to_ipfs in IPFS_MOCK mode, including the local cache."""
    from app.services.ipfs import mock_cid

    monkeypatch.setenv("IPFS_MOCK", "true")
    monkeypatch.setenv("IPFS_CACHE_DIR", str(tmp_path))
    await api.agreement()
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files())   
    assert response.status_code == 201, response.text
    cid = mock_cid(PDF_BYTES)
    assert response.json()["ipfs_metadata_url"] == f"ipfs://{cid}"
    assert (tmp_path / cid).read_bytes() == PDF_BYTES  


@requires_db
async def test_submit_rejects_empty_file(api, monkeypatch):
    monkeypatch.setenv("IPFS_MOCK", "true")
    await api.agreement()
    response = await api.post(SUBMIT_URL, as_=CONTRACTOR, data=FORM, files=_files(content=b""))
    assert response.status_code == 422
    assert response.json()["detail"] == "Uploaded file is empty"


