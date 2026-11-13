"""Response models for the read APIs. Wei amounts are decimal strings (they overflow JavaScript numbers)."""
from __future__ import annotations
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, Field

Role = Literal["client", "contractor", "juror"]


class UserPublic(BaseModel):
    """What anyone may see about an account (shown on listings, orders and chats)."""

    wallet_address: str
    username: str | None = None
    id: UUID | None = None
    display_name: str | None = None
    name: str | None = Field(default=None, description="Best available label: display name, username or short wallet")
    avatar_cid: str | None = None
    headline: str | None = None
    country: str | None = None
    is_seller: bool = False
    created_at: datetime | None = None
    last_seen_at: datetime | None = None


class UserProfile(UserPublic):
    """The signed-in user's own profile."""

    id: UUID
    email: str | None = None
    bio: str | None = None
    website: str | None = None
    languages: list[dict[str, Any]] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    education: list[dict[str, Any]] = Field(default_factory=list)
    certifications: list[dict[str, Any]] = Field(default_factory=list)
    has_password: bool = False
    onboarded: bool = False
    is_demo: bool = False


class TimelineEvent(BaseModel):
    event: str = Field(description="Contract event name, e.g. MilestoneFunded")
    block_number: int
    block_timestamp: datetime | None
    tx_hash: str
    contract_address: str
    data: dict[str, Any] = Field(default_factory=dict, description="Decoded event arguments")


class Deliverable(BaseModel):
    id: UUID
    title: str
    description: str
    attachment_cid: str
    ipfs_url: str
    original_filename: str | None
    content_type: str | None
    size_bytes: int | None
    submitted_by: str
    submitted_at: datetime | None
    anchored_on_chain: bool = Field(description="True when this CID is the one recorded by submitMilestone")


class DisputeSummary(BaseModel):
    id: UUID
    arbitrator_address: str
    arbitrator_dispute_id: int | None
    state: str
    current_round: int
    phase_deadline: datetime | None
    winning_ruling: int | None
    created_at: datetime | None


class MilestoneView(BaseModel):
    id: UUID
    milestone_index: int
    title: str
    amount_wei: str
    deadline: datetime
    state: str
    submission_ipfs_hash: str | None
    submission_ipfs_url: str | None
    deliverables: list[Deliverable]
    dispute: DisputeSummary | None
    timeline: list[TimelineEvent]


class AgreementSummary(BaseModel):
    id: UUID
    chain_id: int
    onchain_agreement_id: int | None
    title: str
    status: str
    role: Role
    client: UserPublic
    contractor: UserPublic
    arbitrator_address: str | None
    created_at: datetime | None
    milestone_count: int
    total_amount_wei: str
    milestone_states: dict[str, int]
    next_deadline: datetime | None = Field(description="Earliest deadline among milestones still awaiting action")


class AgreementDetail(AgreementSummary):
    milestones: list[MilestoneView]
    timeline: list[TimelineEvent] = Field(description="Agreement-level events (AgreementCreated, ...)")


class Page(BaseModel):
    total: int
    limit: int
    offset: int


class AgreementList(Page):
    items: list[AgreementSummary]


class EvidenceView(BaseModel):
    id: UUID
    title: str
    description: str
    file_cid: str
    ipfs_evidence_url: str
    evidence_json_cid: str | None
    submitted_by: str
    submitter_role: Literal["client", "contractor", "other"]
    submitted_at: datetime | None
    submitter: UserPublic | None = None
    anchored_on_chain: bool = Field(default=False, description="True once the party anchored it with submitEvidence")
    anchored_tx_hash: str | None = None


class JurorStatus(BaseModel):
    juror: str
    drawn_votes: int
    committed: bool
    revealed: bool
    vote_choice: int | None = Field(description="Only shown once the juror has revealed")
    slashed_amount: str | None
    user: UserPublic | None = None


class RoundView(BaseModel):
    round_index: int
    drawn_juror_count: int
    commit_deadline: datetime
    reveal_deadline: datetime
    appeal_deadline: datetime | None
    appealed: bool
    votes_committed: int
    votes_revealed: int
    jurors: list[JurorStatus]


class DisputeContext(BaseModel):
    """What the dispute is about, for the parties' pages and for jurors reviewing the case."""

    phase: str = Field(default="WAITING", description="COMMIT | REVEAL | APPEAL | EXECUTION | RESOLVED, by the clock")
    phase_ends_at: datetime | None = None
    court_key: str | None = None
    order_id: UUID | None = None
    order_number: int | None = None
    order_title: str | None = None
    milestone_title: str | None = None
    raised_by: str | None = Field(default=None, description="Wallet that opened the dispute")
    raised_by_role: str | None = None


class DisputeDetail(DisputeSummary, DisputeContext):
    chain_id: int
    court_name: str
    viewer_role: Role
    order_requirements: str | None = None
    milestone_description: str | None = None
    meta_evidence_cid: str | None = None
    deliverables: list[Deliverable] = Field(default_factory=list)
    agreement_id: UUID
    onchain_agreement_id: int | None
    milestone_id: UUID
    milestone_index: int
    amount_wei: str
    deliverable_cid: str | None
    client: UserPublic
    contractor: UserPublic
    evidence_count: int
    rounds: list[RoundView]
    timeline: list[TimelineEvent]


class DisputeListItem(DisputeSummary, DisputeContext):
    court_name: str
    viewer_role: Role
    agreement_id: UUID
    milestone_index: int
    amount_wei: str


class DisputeList(Page):
    items: list[DisputeListItem]