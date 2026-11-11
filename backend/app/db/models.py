"""SQLAlchemy models. Must stay 1:1 with backend/app/db/schema.sql (see tests/test_models.py)."""
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

_UUID_PK = dict(primary_key=True, server_default=text("gen_random_uuid()"))
_NOW = text("CURRENT_TIMESTAMP")
_EMPTY_LIST = text("'[]'::jsonb")
_EMPTY_OBJECT = text("'{}'::jsonb")
_FALSE = text("false")


def _json_list():
    return Column(JSONB, nullable=False, server_default=_EMPTY_LIST)


class User(Base):
    __tablename__ = 'users'
    __table_args__ = (
        Index('idx_users_wallet', 'wallet_address'),
        Index('uq_users_username_lower', text('lower(username)'), unique=True,
              postgresql_where=text('username IS NOT NULL')),
        Index('uq_users_email_lower', text('lower(email)'), unique=True, postgresql_where=text('email IS NOT NULL')),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    wallet_address = Column(String(42), unique=True, nullable=False)
    username = Column(String(50))
    email = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
    display_name = Column(String(80))
    headline = Column(String(140))
    bio = Column(Text)
    country = Column(String(60))
    avatar_cid = Column(String(100))
    website = Column(String(255))
    languages = _json_list()
    skills = _json_list()
    education = _json_list()
    certifications = _json_list()
    is_seller = Column(Boolean, nullable=False, server_default=_FALSE)
    is_demo = Column(Boolean, nullable=False, server_default=_FALSE)
    password_hash = Column(String(255))
    onboarded_at = Column(DateTime(timezone=True))
    last_seen_at = Column(DateTime(timezone=True))
    demo_role = Column(String(20))


class Agreement(Base):
    __tablename__ = 'agreements'
    __table_args__ = (
        UniqueConstraint('chain_id', 'onchain_agreement_id', name='unique_chain_agreement'),
        Index('idx_agreements_client', 'client_id'),
        Index('idx_agreements_contractor', 'contractor_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    chain_id = Column(BigInteger, nullable=False)
    onchain_agreement_id = Column(Numeric(78, 0))
    client_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    contractor_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    arbitrator_address = Column(String(42))
    title = Column(String(255), nullable=False)
    terms_ipfs_hash = Column(String(68), nullable=False)
    status = Column(String(30), nullable=False, default='CREATED', server_default=text("'CREATED'"))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    client = relationship("User", foreign_keys=[client_id])
    contractor = relationship("User", foreign_keys=[contractor_id])
    milestones = relationship("Milestone", back_populates="agreement", cascade="all, delete", passive_deletes=True, order_by="Milestone.milestone_index")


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
    submitted_at = Column(DateTime(timezone=True))

    agreement = relationship("Agreement", back_populates="milestones")
    dispute = relationship("Dispute", back_populates="milestone", uselist=False)
    submissions = relationship("MilestoneSubmission", back_populates="milestone", cascade="all, delete",
                               passive_deletes=True, order_by="MilestoneSubmission.created_at")


class MilestoneSubmission(Base):
    __tablename__ = 'milestone_submissions'
    __table_args__ = (Index('idx_milestone_submissions_milestone', 'milestone_id'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    milestone_id = Column(UUID(as_uuid=True), ForeignKey('milestones.id', ondelete='CASCADE'), nullable=False)
    submitter_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    attachment_cid = Column(String(68), nullable=False)
    original_filename = Column(String(255))
    content_type = Column(String(127))
    size_bytes = Column(BigInteger)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    milestone = relationship("Milestone", back_populates="submissions")
    submitter = relationship("User")


class Dispute(Base):
    __tablename__ = 'disputes'
    __table_args__ = (
        UniqueConstraint('chain_id', 'arbitrator_address', 'arbitrator_dispute_id', name='unique_arbitrator_dispute'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    milestone_id = Column(UUID(as_uuid=True), ForeignKey('milestones.id'), unique=True, nullable=False)
    chain_id = Column(BigInteger, nullable=False)
    arbitrator_address = Column(String(42), nullable=False)
    arbitrator_dispute_id = Column(Numeric(78, 0))
    current_round = Column(Integer, nullable=False, default=1, server_default=text("1"))
    state = Column(String(30), nullable=False, default='WAITING', server_default=text("'WAITING'"))
    phase_deadline = Column(DateTime(timezone=True))
    subcourt_id = Column(Integer, nullable=False, default=0, server_default=text("0"))
    winning_ruling = Column(Integer, default=None)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
    raised_by_id = Column(UUID(as_uuid=True), ForeignKey('users.id'))

    milestone = relationship("Milestone", back_populates="dispute")
    raised_by = relationship("User", foreign_keys=[raised_by_id])
    evidence = relationship("DisputeEvidence", back_populates="dispute", order_by="DisputeEvidence.submitted_at")
    voting_rounds = relationship("VotingRound", back_populates="dispute", order_by="VotingRound.round_index")
    juror_draws = relationship("JurorDraw", back_populates="dispute",
                               order_by="[JurorDraw.round_index, JurorDraw.juror_id]")


class DisputeEvidence(Base):
    __tablename__ = 'dispute_evidence'
    __table_args__ = (Index('idx_dispute_evidence_dispute', 'dispute_id'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    dispute_id = Column(UUID(as_uuid=True), ForeignKey('disputes.id'), nullable=False)
    submitter_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    ipfs_hash = Column(String(68), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    evidence_json_cid = Column(String(68))
    submitted_at = Column(DateTime(timezone=True), server_default=_NOW)
    anchored_tx_hash = Column(String(66))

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
    appeal_deadline = Column(DateTime(timezone=True))
    appealed = Column(Boolean, default=False, server_default=text("false"))

    dispute = relationship("Dispute", back_populates="voting_rounds")


class JurorDraw(Base):
    __tablename__ = 'juror_draws'
    __table_args__ = (
        UniqueConstraint('dispute_id', 'round_index', 'juror_id', name='unique_round_juror'),
        Index('idx_juror_draws_juror', 'juror_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    dispute_id = Column(UUID(as_uuid=True), ForeignKey('disputes.id'), nullable=False)
    round_index = Column(Integer, nullable=False)
    juror_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    drawn_votes = Column(Integer, nullable=False)
    committed_at = Column(DateTime(timezone=True))
    revealed_at = Column(DateTime(timezone=True))
    vote_choice = Column(Integer)
    slashed_amount = Column(Numeric(78, 0))

    dispute = relationship("Dispute", back_populates="juror_draws")
    juror = relationship("User")


class ChainEvent(Base):
    __tablename__ = 'chain_events'
    __table_args__ = (
        UniqueConstraint('chain_id', 'tx_hash', 'log_index', name='unique_chain_log'),
        Index('idx_chain_events_agreement', 'agreement_id'),
        Index('idx_chain_events_dispute', 'dispute_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    chain_id = Column(BigInteger, nullable=False)
    contract_address = Column(String(42), nullable=False)
    event_name = Column(String(64), nullable=False)
    block_number = Column(BigInteger, nullable=False)
    block_timestamp = Column(DateTime(timezone=True))
    tx_hash = Column(String(66), nullable=False)
    log_index = Column(Integer, nullable=False)
    agreement_id = Column(UUID(as_uuid=True), ForeignKey('agreements.id', ondelete='CASCADE'))
    milestone_id = Column(UUID(as_uuid=True), ForeignKey('milestones.id', ondelete='CASCADE'))
    dispute_id = Column(UUID(as_uuid=True), ForeignKey('disputes.id', ondelete='CASCADE'))
    payload = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class ChainCursor(Base):
    __tablename__ = 'chain_cursors'

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    name = Column(String(200), unique=True, nullable=False)
    block_number = Column(BigInteger, nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=_NOW)


# ------------------------------------------------------------------------------------------------ marketplace
class Service(Base):
    __tablename__ = 'services'
    __table_args__ = (
        Index('idx_services_seller', 'seller_id'),
        Index('idx_services_category', 'category_slug', 'subcategory_slug'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    seller_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    title = Column(String(120), nullable=False)
    category_slug = Column(String(80), nullable=False)
    subcategory_slug = Column(String(80), nullable=False)
    description = Column(Text, nullable=False)
    tags = _json_list()
    images = _json_list()
    packages = _json_list()
    faqs = _json_list()
    requirements = Column(Text, nullable=False, server_default=text("''"))
    status = Column(String(20), nullable=False, server_default=text("'ACTIVE'"))
    min_price_wei = Column(Numeric(78, 0), nullable=False, server_default=text("0"))
    min_delivery_days = Column(Integer, nullable=False, server_default=text("1"))
    rating_sum = Column(Integer, nullable=False, server_default=text("0"))
    rating_count = Column(Integer, nullable=False, server_default=text("0"))
    orders_completed = Column(Integer, nullable=False, server_default=text("0"))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
    updated_at = Column(DateTime(timezone=True), server_default=_NOW)

    seller = relationship("User")


class Favorite(Base):
    __tablename__ = 'favorites'
    __table_args__ = (UniqueConstraint('user_id', 'service_id', name='unique_favorite'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    user_id = Column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    service_id = Column(UUID(as_uuid=True), ForeignKey('services.id', ondelete='CASCADE'), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)


class Order(Base):
    __tablename__ = 'orders'
    __table_args__ = (
        Index('idx_orders_client', 'client_id'),
        Index('idx_orders_contractor', 'contractor_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    order_number = Column(BigInteger, Identity(), unique=True)
    service_id = Column(UUID(as_uuid=True), ForeignKey('services.id', ondelete='SET NULL'))
    package_tier = Column(String(20))
    client_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    contractor_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    initiated_by = Column(String(12), nullable=False)
    title = Column(String(160), nullable=False)
    requirements = Column(Text, nullable=False, server_default=text("''"))
    category_slug = Column(String(80))
    court_key = Column(String(40))
    chain_id = Column(BigInteger, nullable=False)
    arbitrator_address = Column(String(42), nullable=False)
    status = Column(String(20), nullable=False, server_default=text("'REQUESTED'"))
    meta_evidence_cid = Column(String(100))
    agreement_id = Column(UUID(as_uuid=True), ForeignKey('agreements.id', ondelete='SET NULL'), unique=True)
    close_reason = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
    accepted_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    closed_at = Column(DateTime(timezone=True))

    client = relationship("User", foreign_keys=[client_id])
    contractor = relationship("User", foreign_keys=[contractor_id])
    service = relationship("Service")
    agreement = relationship("Agreement")
    milestones = relationship("OrderMilestone", back_populates="order", cascade="all, delete", passive_deletes=True,
                              order_by="OrderMilestone.position")


class OrderMilestone(Base):
    __tablename__ = 'order_milestones'
    __table_args__ = (UniqueConstraint('order_id', 'position', name='unique_order_milestone'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    order_id = Column(UUID(as_uuid=True), ForeignKey('orders.id', ondelete='CASCADE'), nullable=False)
    position = Column(Integer, nullable=False)
    title = Column(String(160), nullable=False)
    description = Column(Text, nullable=False, server_default=text("''"))
    amount_wei = Column(Numeric(78, 0), nullable=False)
    delivery_days = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, server_default=text("'AGREED'"))
    proposed_by_id = Column(UUID(as_uuid=True), ForeignKey('users.id'))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    order = relationship("Order", back_populates="milestones")


class OrderEvent(Base):
    __tablename__ = 'order_events'
    __table_args__ = (Index('idx_order_events_order', 'order_id'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    order_id = Column(UUID(as_uuid=True), ForeignKey('orders.id', ondelete='CASCADE'), nullable=False)
    actor_id = Column(UUID(as_uuid=True), ForeignKey('users.id'))
    type = Column(String(40), nullable=False)
    data = Column(JSONB, nullable=False, server_default=_EMPTY_OBJECT)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    actor = relationship("User")


class Conversation(Base):
    __tablename__ = 'conversations'
    __table_args__ = (
        Index('uq_conversations_direct', 'user_a_id', 'user_b_id', unique=True,
              postgresql_where=text('order_id IS NULL')),
        Index('idx_conversations_user_b', 'user_b_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    user_a_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    user_b_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    order_id = Column(UUID(as_uuid=True), ForeignKey('orders.id', ondelete='CASCADE'), unique=True)
    service_id = Column(UUID(as_uuid=True), ForeignKey('services.id', ondelete='SET NULL'))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
    last_message_at = Column(DateTime(timezone=True))
    a_last_read_at = Column(DateTime(timezone=True))
    b_last_read_at = Column(DateTime(timezone=True))

    user_a = relationship("User", foreign_keys=[user_a_id])
    user_b = relationship("User", foreign_keys=[user_b_id])
    order = relationship("Order")


class Message(Base):
    __tablename__ = 'messages'
    __table_args__ = (Index('idx_messages_conversation', 'conversation_id', 'created_at'),)

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    conversation_id = Column(UUID(as_uuid=True), ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False)
    sender_id = Column(UUID(as_uuid=True), ForeignKey('users.id'))
    kind = Column(String(20), nullable=False, server_default=text("'text'"))
    body = Column(Text, nullable=False, server_default=text("''"))
    attachments = _json_list()
    data = Column(JSONB, nullable=False, server_default=_EMPTY_OBJECT)
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    sender = relationship("User")


class Review(Base):
    __tablename__ = 'reviews'
    __table_args__ = (
        UniqueConstraint('order_id', 'reviewer_id', name='unique_order_reviewer'),
        CheckConstraint('rating >= 1 AND rating <= 5', name='reviews_rating_range'),
        Index('idx_reviews_reviewee', 'reviewee_id'),
        Index('idx_reviews_service', 'service_id'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    order_id = Column(UUID(as_uuid=True), ForeignKey('orders.id', ondelete='CASCADE'), nullable=False)
    service_id = Column(UUID(as_uuid=True), ForeignKey('services.id', ondelete='SET NULL'))
    reviewer_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    reviewee_id = Column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    reviewer_role = Column(String(12), nullable=False)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=False, server_default=text("''"))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)

    reviewer = relationship("User", foreign_keys=[reviewer_id])


class Notification(Base):
    __tablename__ = 'notifications'
    __table_args__ = (
        UniqueConstraint('user_id', 'dedupe_key', name='unique_notification_dedupe'),
        Index('idx_notifications_user', 'user_id', 'created_at'),
    )

    id = Column(UUID(as_uuid=True), **_UUID_PK)
    user_id = Column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    type = Column(String(40), nullable=False)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False, server_default=text("''"))
    link = Column(String(255))
    data = Column(JSONB, nullable=False, server_default=_EMPTY_OBJECT)
    dedupe_key = Column(String(200))
    read_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=_NOW)
