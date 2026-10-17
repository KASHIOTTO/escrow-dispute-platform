from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal, Mapping
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from app.services.ipfs import pin_file_to_ipfs

router = APIRouter(prefix="/api/v1", tags=["deliverables"])

PinFile = Callable[..., Awaitable[str]]


class SubmissionResponse(BaseModel):
    """Spec §API Endpoint Specifications — 1. Deliverable Submission Endpoint (201 Created)."""

    milestone_id: UUID
    status: Literal["SUBMITTED"]
    ipfs_metadata_url: str = Field(pattern=r"^ipfs://\S+$")
    submitted_at: datetime


def get_ipfs_pinner() -> PinFile:
    """Dependency hook so tests (and alternative pinning services) can swap the IPFS backend."""
    return pin_file_to_ipfs


@router.post(
    "/agreements/{agreement_id}/milestones/{milestone_id}/submit",
    response_model=SubmissionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a milestone deliverable to IPFS",
)
async def submit_deliverable(
    agreement_id: UUID,
    milestone_id: UUID,
    file: Annotated[UploadFile, File(description="Binary deliverable artifact")],
    submission_title: Annotated[str, Form(min_length=1, max_length=255)],
    deliverable_description: Annotated[str, Form(min_length=1, max_length=5000)],
    pin_file: Annotated[PinFile, Depends(get_ipfs_pinner)],
) -> SubmissionResponse:
    # Mock submission: no DB write or JWT check yet. The on-chain submitMilestone() call made by the
    # contractor's wallet is what moves the milestone to SUBMITTED; the indexer mirrors it into Postgres.
    title, description = submission_title.strip(), deliverable_description.strip()
    if not title or not description:
        raise HTTPException(status_code=422, detail="submission_title and deliverable_description must not be blank")

    metadata: Mapping[str, Any] = {
        "agreement_id": str(agreement_id),
        "milestone_id": str(milestone_id),
        "submission_title": title,
        "deliverable_description": description,
        "original_filename": file.filename,
        "content_type": file.content_type,
    }
    cid = await pin_file(file, metadata, name=title)

    return SubmissionResponse(
        milestone_id=milestone_id,
        status="SUBMITTED",
        ipfs_metadata_url=f"ipfs://{cid}",
        submitted_at=datetime.now(timezone.utc),
    )
