from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.api.routes import SubmissionResponse
from tests.conftest import SAMPLE_CID, RecordingPinner

AGREEMENT_ID = "a0d2e3f0-786c-4b2a-8070-0123456789ab"
MILESTONE_ID = "b0e3f4a1-897d-4c3e-9081-123456789abc"
SUBMIT_URL = f"/api/v1/agreements/{AGREEMENT_ID}/milestones/{MILESTONE_ID}/submit"
FORM = {
    "submission_title": "Frontend Interface Implementation",
    "deliverable_description": "Completed responsive dashboard components with wallet integration.",
}
PDF_BYTES = b"%PDF-1.7\n\x00\x01\x02binary-deliverable\xff\xfe"


def _files(content: bytes = PDF_BYTES, name: str = "deliverable.pdf", content_type: str = "application/pdf"):
    return {"file": (name, content, content_type)}


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "escrow-backend"}


def test_submit_returns_201_and_submission_response(client, fake_pinner):
    before = datetime.now(timezone.utc)
    response = client.post(SUBMIT_URL, data=FORM, files=_files())

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"milestone_id", "status", "ipfs_metadata_url", "submitted_at"}
    parsed = SubmissionResponse.model_validate(body)
    assert str(parsed.milestone_id) == MILESTONE_ID
    assert parsed.status == "SUBMITTED"
    assert parsed.ipfs_metadata_url == f"ipfs://{SAMPLE_CID}"
    assert parsed.submitted_at.tzinfo is not None
    assert before - timedelta(seconds=1) <= parsed.submitted_at <= datetime.now(timezone.utc) + timedelta(seconds=1)


def test_submit_forwards_binary_file_and_metadata_to_ipfs(client, fake_pinner):
    client.post(SUBMIT_URL, data=FORM, files=_files())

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


def test_submit_rejects_non_uuid_path_params(client, fake_pinner):
    response = client.post("/api/v1/agreements/1/milestones/1/submit", data=FORM, files=_files())
    assert response.status_code == 422
    assert {err["loc"][-1] for err in response.json()["detail"]} == {"agreement_id", "milestone_id"}
    assert fake_pinner.calls == []


def test_submit_requires_file(client, fake_pinner):
    response = client.post(SUBMIT_URL, data=FORM)
    assert response.status_code == 422
    assert any(err["loc"][-1] == "file" for err in response.json()["detail"])


def test_submit_requires_title_and_description(client, fake_pinner):
    response = client.post(SUBMIT_URL, files=_files())
    assert response.status_code == 422
    missing = {err["loc"][-1] for err in response.json()["detail"]}
    assert {"submission_title", "deliverable_description"} <= missing


def test_submit_rejects_blank_title(client, fake_pinner):
    response = client.post(SUBMIT_URL, data={**FORM, "submission_title": "   "}, files=_files())
    assert response.status_code == 422
    assert fake_pinner.calls == []


def test_submit_rejects_overlong_title(client, fake_pinner):
    response = client.post(SUBMIT_URL, data={**FORM, "submission_title": "x" * 256}, files=_files())
    assert response.status_code == 422


def test_submit_surfaces_ipfs_failure_as_502(client):
    from app.api.routes import get_ipfs_pinner
    from app.main import app

    failing = RecordingPinner(error=HTTPException(status_code=502, detail="Pinata rejected the request (HTTP 401)"))
    app.dependency_overrides[get_ipfs_pinner] = lambda: failing
    response = client.post(SUBMIT_URL, data=FORM, files=_files())
    assert response.status_code == 502
    assert response.json() == {"detail": "Pinata rejected the request (HTTP 401)"}


def test_submit_with_ipfs_mock_mode_end_to_end(client, monkeypatch):
    """No dependency override: exercises the real pin_file_to_ipfs in IPFS_MOCK mode."""
    from app.services.ipfs import mock_cid

    monkeypatch.setenv("IPFS_MOCK", "true")
    url = f"/api/v1/agreements/{uuid4()}/milestones/{uuid4()}/submit"
    response = client.post(url, data=FORM, files=_files())
    assert response.status_code == 201, response.text
    assert response.json()["ipfs_metadata_url"] == f"ipfs://{mock_cid(PDF_BYTES)}"


def test_submit_rejects_empty_file(client, monkeypatch):
    monkeypatch.setenv("IPFS_MOCK", "true")
    response = client.post(SUBMIT_URL, data=FORM, files=_files(content=b""))
    assert response.status_code == 422
    assert response.json()["detail"] == "Uploaded file is empty"


def test_openapi_documents_multipart_submission_contract(client):
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit"]["post"]
    assert "multipart/form-data" in operation["requestBody"]["content"]
    assert operation["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/SubmissionResponse"
    )
    params = {p["name"]: p["schema"] for p in operation["parameters"]}
    assert params["agreement_id"]["format"] == "uuid"
    assert params["milestone_id"]["format"] == "uuid"
    required = set(schema["components"]["schemas"]["SubmissionResponse"]["required"])
    assert required == {"milestone_id", "status", "ipfs_metadata_url", "submitted_at"}


def test_cors_allows_vite_frontend(client):
    response = client.options(
        SUBMIT_URL,
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
