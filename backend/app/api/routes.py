"""Spec endpoint 1: deliverable submission (POST /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal, Mapping
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.datastructures import UploadFile as StarletteUploadFile
 
from app.api.deps import CurrentUser, DbSession
from app.core.cid import cid_v0_to_bytes32
from app.core.config import env_float
from app.db.models import Agreement, Milestone, MilestoneSubmission

from app.services.ipfs import pin_file_to_ipfs

router = APIRouter(prefix="/api/v1", tags=["deliverables"])

PinFile = Callable[..., Awaitable[str]]


class SubmissionResponse(BaseModel):
    """Spec §API Endpoint Specifications — 1. Deliverable Submission Endpoint (201 Created)."""

    milestone_id: UUID
    status: Literal["SUBMITTED"]
    ipfs_metadata_url: str = Field(pattern=r"^ipfs://\S+$")
    submitted_at: datetime


class DeliverableSubmission(BaseModel):
    """Spec request payload. `ipfs_attachment_cid` comes from POST /api/v1/ipfs/upload (or any CIDv0 pin)."""

    submission_title: str = Field(min_length=1, max_length=255)
    deliverable_description: str = Field(min_length=1, max_length=5000)
    ipfs_attachment_cid: str | None = Field(default=None, description="CIDv0 (Qm...) of an already pinned file")

    @field_validator("submission_title", "deliverable_description")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("ipfs_attachment_cid")
    @classmethod
    def _cid_v0(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        try:
            cid_v0_to_bytes32(value)  # the escrow stores only the 32-byte digest, so the CID must be v0
        except ValueError as exc:
            raise ValueError("must be a CIDv0 (Qm...) because the escrow stores its 32-byte digest") from exc
        return value


def get_ipfs_pinner() -> PinFile:
    """Dependency hook so tests (and alternative pinning services) can swap the IPFS backend."""
    return pin_file_to_ipfs


_SUBMISSION_SCHEMA = DeliverableSubmission.model_json_schema()
_MULTIPART_SCHEMA = {
    "type": "object",
    "required": ["submission_title", "deliverable_description"],
    "properties": {
        "submission_title": {"type": "string", "maxLength": 255},
        "deliverable_description": {"type": "string", "maxLength": 5000},
        "file": {"type": "string", "format": "binary", "description": "Deliverable to pin (or send ipfs_attachment_cid)"},
        "ipfs_attachment_cid": {"type": "string", "description": "CIDv0 of an already pinned file"},
    },
}


def _validation_error(errors: list[dict[str, Any]]) -> RequestValidationError:
    return RequestValidationError([{**err, "loc": ("body", *err.get("loc", ()))} for err in errors])


async def _read_submission(request: Request) -> tuple[DeliverableSubmission, StarletteUploadFile | None]:
    content_type = request.headers.get("content-type", "")
    upload: StarletteUploadFile | None = None
    if content_type.startswith("application/json"):
        try:
            raw: Any = await request.json()
        except ValueError as exc:
            raise _validation_error([{"type": "json_invalid", "loc": (), "msg": "Invalid JSON body", "input": None}]) from exc
        if not isinstance(raw, dict):
            raise _validation_error([{"type": "dict_type", "loc": (), "msg": "Body must be a JSON object", "input": raw}])
    else:
        form = await request.form()
        raw = {key: value for key, value in form.items() if not isinstance(value, StarletteUploadFile)}
        candidate = form.get("file")
        upload = candidate if isinstance(candidate, StarletteUploadFile) else None
    try:
        fields = DeliverableSubmission.model_validate(raw)
    except ValidationError as exc:
        raise _validation_error(exc.errors(include_url=False)) from exc
    if upload is None and fields.ipfs_attachment_cid is None:
        raise _validation_error([{"type": "missing", "loc": ("file",), "input": None,
                                  "msg": "Field required: upload a file or send ipfs_attachment_cid"}])
    if upload is not None and fields.ipfs_attachment_cid is not None:
        raise _validation_error([{"type": "value_error", "loc": ("ipfs_attachment_cid",), "input": None,
                                  "msg": "Send either a file or ipfs_attachment_cid, not both"}])
    return fields, upload


async def load_milestone(db: AsyncSession, agreement_id: UUID, milestone_id: UUID) -> Milestone:
    """Load a milestone (with its agreement), waiting briefly for the indexer when it was funded seconds ago."""
    deadline = asyncio.get_running_loop().time() + env_float("INDEXER_WAIT_SECONDS", 5.0)
    while True:
        milestone = (await db.execute(
            select(Milestone).where(Milestone.id == milestone_id).options(selectinload(Milestone.agreement))
        )).scalar_one_or_none()
        if milestone is not None or asyncio.get_running_loop().time() >= deadline:
            break
        # READ COMMITTED: every SELECT takes a fresh snapshot, so the next poll sees rows the indexer committed.
        await asyncio.sleep(0.25)
    if milestone is None:
        agreement = await db.get(Agreement, agreement_id)
        if agreement is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Agreement not found (it may not be indexed yet)")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone not found; it must be funded on-chain first")
    if milestone.agreement_id != agreement_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone does not belong to this agreement")
    return milestone


@router.post(
    "/agreements/{agreement_id}/milestones/{milestone_id}/submit",
    response_model=SubmissionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a milestone deliverable (contractor only)",
    description=(
        "Send the spec's JSON body with `ipfs_attachment_cid`, or multipart form data with either a `file` (pinned "
        "to IPFS here) or `ipfs_attachment_cid`. Only the agreement's contractor may submit, and only while the "
        "milestone is DEPOSITED (or SUBMITTED, for a revised delivery). Afterwards the contractor anchors the CID on-chain with submitMilestone()."
    ),
    responses={403: {"description": "Caller is not the contractor"}, 404: {"description": "Not indexed / unknown"},
               409: {"description": "Milestone is not DEPOSITED or SUBMITTED"}},
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": _SUBMISSION_SCHEMA},
        "multipart/form-data": {"schema": _MULTIPART_SCHEMA},
    }}},
)
async def submit_deliverable(
    agreement_id: UUID,
    milestone_id: UUID,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    pin_file: Annotated[PinFile, Depends(get_ipfs_pinner)],
) -> SubmissionResponse:
    fields, upload = await _read_submission(request)
    milestone = await load_milestone(db, agreement_id, milestone_id)
    agreement = milestone.agreement
    if agreement.contractor_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the agreement's contractor can submit deliverables")
    if milestone.state not in ("DEPOSITED", "SUBMITTED"):  # SUBMITTED: a revised delivery replaces the last one
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Milestone is {milestone.state}; deliverables can only be submitted while it is DEPOSITED "
                            "or (as a revision) SUBMITTED")

    filename = content_type = None
    size_bytes: int | None = None
    if upload is not None:
        metadata: Mapping[str, Any] = {
            "agreement_id": str(agreement_id),
            "milestone_id": str(milestone_id),
            "submission_title": fields.submission_title,
            "deliverable_description": fields.deliverable_description,
            "original_filename": upload.filename,
            "content_type": upload.content_type,
            "submitted_by": user.wallet_address,
        }
        cid = await pin_file(upload, metadata, name=fields.submission_title)
        filename, content_type, size_bytes = upload.filename, upload.content_type, upload.size
    else:
        cid = fields.ipfs_attachment_cid

    submitted_at = datetime.now(timezone.utc)
    db.add(MilestoneSubmission(
        milestone_id=milestone.id,
        submitter_id=user.id,
        title=fields.submission_title,
        description=fields.deliverable_description,
        attachment_cid=cid,
        original_filename=(filename or None) and filename[:255],
        content_type=(content_type or None) and content_type[:127],
        size_bytes=size_bytes,
        created_at=submitted_at,
    ))
    await db.commit()

    return SubmissionResponse(
        milestone_id=milestone_id,
        status="SUBMITTED",
        ipfs_metadata_url=f"ipfs://{cid}",
        submitted_at=submitted_at,
    )
