"""SQLAlchemy models. Must stay 1:1 with backend/app/db/schema.sql (see tests/test_models.py)."""
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

_UUID_PK = dict(primary_key=True, server_default=text("gen_random_uuid()"))
_NOW = text("CURRENT_TIMESTAMP")


class User(Base):
    __tablename__ = 'users'
    __table_args__ = (Index('idx_users_wallet', 'wallet_address'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    wallet_address = Column(String(42), unique=True, nullable=False)
    username = Column(String(50))
    email = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)


class Agreement(Base):
    __tablename__ = 'agreements'
    __table_args__ = (UniqueConstraint('chain_id', 'onchain_agreement_id', name='unique_chain_agreement'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    chain_id = Column(BigInteger, nullable=False)
    onchain_agreement_id = Column(Numeric(78, 0))
    client_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    contractor_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    title = Column(String(255), nullable=False)
    terms_ipfs_hash = Column(String(68), nullable=False)
    status = Column(String(30), nullable=False, default='CREATED', server_default=text("'CREATED'"))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    client = relationship("User", foreign_keys=[client_id])
    contractor = relationship("User", foreign_keys=[contractor_id])
    milestones = relationship("Milestone", back_populates="agreement", cascade="all, delete", passive_deletes=True)


class Milestone(Base):
    __tablename__ = 'milestones'
    __table_args__ = (UniqueConstraint('agreement_id', 'milestone_index', name='unique_agreement_milestone'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    agreement_id = Column(UUID(as_uuid=True), ForeignKey('agreements.id', ondelete='CASCADE'), nullable=False)
    milestone_index = Column(Integer, nullable=False)
    title = Column(String(255), nullable=False)
    amount_wei = Column(Numeric(78, 0), nullable=False)
    deadline = Column(DateTime(timezone=True), nullable=False)
    state = Column(String(30), nullable=False, default='INITIALIZED', server_default=text("'INITIALIZED'"))
    submission_ipfs_hash = Column(String(68))

    agreement = relationship("Agreement", back_populates="milestones")
    dispute = relationship("Dispute", back_populates="milestone", uselist=False)


class Dispute(Base):
    __tablename__ = 'disputes'

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    milestone_id = Column(UUID(as_uuid=True), ForeignKey('milestones.id'), unique=True, nullable=False)
    arbitrator_dispute_id = Column(Numeric(78, 0), unique=True)
    current_round = Column(Integer, nullable=False, default=1, server_default=text("1"))
    state = Column(String(30), nullable=False, default='WAITING', server_default=text("'WAITING'"))
    winning_ruling = Column(Integer, default=None)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    milestone = relationship("Milestone", back_populates="dispute")
    evidence = relationship("DisputeEvidence", back_populates="dispute")
    voting_rounds = relationship("VotingRound", back_populates="dispute", order_by="VotingRound.round_index")


class DisputeEvidence(Base):
    __tablename__ = 'dispute_evidence'

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    dispute_id = Column(UUID(as_uuid=True), ForeignKey('disputes.id'), nullable=False)
    submitter_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    ipfs_hash = Column(String(68), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    submitted_at = Column(DateTime(timezone=True), server_default=_NOW)

    dispute = relationship("Dispute", back_populates="evidence")
    submitter = relationship("User")


class VotingRound(Base):
    __tablename__ = 'voting_rounds'
    __table_args__ = (UniqueConstraint('dispute_id', 'round_index', name='unique_dispute_round'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    dispute_id = Column(UUID(as_uuid=True), ForeignKey('disputes.id'), nullable=False)
    round_index = Column(Integer, nullable=False)
    drawn_juror_count = Column(Integer, nullable=False)
    commit_deadline = Column(DateTime(timezone=True), nullable=False)
    reveal_deadline = Column(DateTime(timezone=True), nullable=False)
    appealed = Column(Boolean, default=False, server_default=text("false"))

    dispute = relationship("Dispute", back_populates="voting_rounds")
