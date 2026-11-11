-- Off-chain relational schema (PostgreSQL 15). Source of truth for backend/app/db/models.py.
-- Applied by `python -m app.db.init` every time the stack starts (the `migrate` service in docker-compose.yml).
-- Every statement is idempotent, so the database is persistent: new tables are created in place, and changes to
-- existing tables go in the "Migrations" section at the bottom as ALTER TABLE ... IF NOT EXISTS statements.

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    wallet_address VARCHAR(42) UNIQUE NOT NULL,
    username VARCHAR(50),
    email VARCHAR(255),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    -- Marketplace profile
    display_name VARCHAR(80),
    headline VARCHAR(140),
    bio TEXT,
    country VARCHAR(60),
    avatar_cid VARCHAR(100),
    website VARCHAR(255),
    languages JSONB NOT NULL DEFAULT '[]'::jsonb,        -- [{"language": "English", "level": "Fluent"}]
    skills JSONB NOT NULL DEFAULT '[]'::jsonb,           -- ["Logo design", ...]
    education JSONB NOT NULL DEFAULT '[]'::jsonb,        -- [{"school", "degree", "year"}]
    certifications JSONB NOT NULL DEFAULT '[]'::jsonb,   -- [{"name", "issuer", "year"}]
    is_seller BOOLEAN NOT NULL DEFAULT FALSE,
    is_demo BOOLEAN NOT NULL DEFAULT FALSE,              -- seeded demo account (python -m app.seed)
    -- Optional password login (scrypt); the wallet stays the account's identity.
    password_hash VARCHAR(255),
    onboarded_at TIMESTAMP WITH TIME ZONE,
    last_seen_at TIMESTAMP WITH TIME ZONE,
    demo_role VARCHAR(20)                                -- client | seller | juror, for the demo sign-in list
);

CREATE INDEX IF NOT EXISTS idx_users_wallet ON users(wallet_address);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_username_lower ON users (lower(username)) WHERE username IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email)) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS agreements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chain_id BIGINT NOT NULL,
    onchain_agreement_id NUMERIC(78, 0),
    client_id UUID NOT NULL REFERENCES users(id),
    contractor_id UUID NOT NULL REFERENCES users(id),
    -- Arbitrator (court) named in AgreementCreated; used to link DisputeRaised to court events.
    arbitrator_address VARCHAR(42),
    title VARCHAR(255) NOT NULL,
    terms_ipfs_hash VARCHAR(68) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_chain_agreement UNIQUE (chain_id, onchain_agreement_id)
);

CREATE INDEX IF NOT EXISTS idx_agreements_client ON agreements(client_id);
CREATE INDEX IF NOT EXISTS idx_agreements_contractor ON agreements(contractor_id);

CREATE TABLE IF NOT EXISTS milestones (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agreement_id UUID NOT NULL REFERENCES agreements(id) ON DELETE CASCADE,
    milestone_index INT NOT NULL,
    title VARCHAR(255) NOT NULL,
    amount_wei NUMERIC(78, 0) NOT NULL,
    deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    state VARCHAR(30) NOT NULL DEFAULT 'INITIALIZED',
    submission_ipfs_hash VARCHAR(68),
    -- Block time of the latest MilestoneSubmitted: the review period (auto-release) counts from here.
    submitted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT unique_agreement_milestone UNIQUE (agreement_id, milestone_index)
);

-- Off-chain deliverable metadata posted through POST .../milestones/{id}/submit. The CID that is
-- anchored on-chain (milestones.submission_ipfs_hash) is matched against attachment_cid.
CREATE TABLE IF NOT EXISTS milestone_submissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    milestone_id UUID NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
    submitter_id UUID NOT NULL REFERENCES users(id),
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    attachment_cid VARCHAR(68) NOT NULL,
    original_filename VARCHAR(255),
    content_type VARCHAR(127),
    size_bytes BIGINT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_milestone_submissions_milestone ON milestone_submissions(milestone_id);

CREATE TABLE IF NOT EXISTS disputes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    milestone_id UUID UNIQUE NOT NULL REFERENCES milestones(id),
    chain_id BIGINT NOT NULL,
    arbitrator_address VARCHAR(42) NOT NULL,
    arbitrator_dispute_id NUMERIC(78, 0),
    -- 1-based count of rounds started (round 0 on-chain is current_round 1).    
    current_round INT NOT NULL DEFAULT 1,
    -- WAITING | COMMIT | REVEAL | APPEAL | RESOLVED
    state VARCHAR(30) NOT NULL DEFAULT 'WAITING',
    phase_deadline TIMESTAMP WITH TIME ZONE,
    subcourt_id INT NOT NULL DEFAULT 0,
    winning_ruling INT DEFAULT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    -- The party whose transaction raised the dispute.
    raised_by_id UUID REFERENCES users(id),
    CONSTRAINT unique_arbitrator_dispute UNIQUE (chain_id, arbitrator_address, arbitrator_dispute_id)
);

CREATE TABLE IF NOT EXISTS dispute_evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_id UUID NOT NULL REFERENCES disputes(id),
    submitter_id UUID NOT NULL REFERENCES users(id),
    ipfs_hash VARCHAR(68) NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    -- ERC-1497 evidence JSON ({name, description, fileURI}) pinned by the API.
    evidence_json_cid VARCHAR(68),
    submitted_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    -- Transaction of the ERC-1497 Evidence event that anchored this evidence on-chain (NULL until indexed).
    anchored_tx_hash VARCHAR(66)
);

CREATE INDEX IF NOT EXISTS idx_dispute_evidence_dispute ON dispute_evidence(dispute_id);

CREATE TABLE IF NOT EXISTS voting_rounds (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_id UUID NOT NULL REFERENCES disputes(id),
    -- 0-based round index, as emitted by the court (J_r = J_0 * 2^r).
    round_index INT NOT NULL,
    drawn_juror_count INT NOT NULL,
    commit_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    reveal_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    appeal_deadline TIMESTAMP WITH TIME ZONE,
    appealed BOOLEAN DEFAULT FALSE,
    CONSTRAINT unique_dispute_round UNIQUE (dispute_id, round_index)
);

-- One row per juror per round (a juror drawn for several seats has drawn_votes > 1).
CREATE TABLE IF NOT EXISTS juror_draws (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_id UUID NOT NULL REFERENCES disputes(id),
    round_index INT NOT NULL,
    juror_id UUID NOT NULL REFERENCES users(id),
    drawn_votes INT NOT NULL,
    committed_at TIMESTAMP WITH TIME ZONE,
    revealed_at TIMESTAMP WITH TIME ZONE,
    vote_choice INT,
    slashed_amount NUMERIC(78, 0),
    CONSTRAINT unique_round_juror UNIQUE (dispute_id, round_index, juror_id)
);

CREATE INDEX IF NOT EXISTS idx_juror_draws_juror ON juror_draws(juror_id);

-- Append-only log of every indexed contract event: the timeline behind the read APIs.
CREATE TABLE IF NOT EXISTS chain_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chain_id BIGINT NOT NULL,
    contract_address VARCHAR(42) NOT NULL,
    event_name VARCHAR(64) NOT NULL,
    block_number BIGINT NOT NULL,
    block_timestamp TIMESTAMP WITH TIME ZONE,
    tx_hash VARCHAR(66) NOT NULL,
    log_index INT NOT NULL,
    agreement_id UUID REFERENCES agreements(id) ON DELETE CASCADE,
    milestone_id UUID REFERENCES milestones(id) ON DELETE CASCADE,
    dispute_id UUID REFERENCES disputes(id) ON DELETE CASCADE,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT unique_chain_log UNIQUE (chain_id, tx_hash, log_index)
);

CREATE INDEX IF NOT EXISTS idx_chain_events_agreement ON chain_events(agreement_id);
CREATE INDEX IF NOT EXISTS idx_chain_events_dispute ON chain_events(dispute_id);

-- Last block each chain worker (indexer) has fully processed. Stored next to the data it produced, so the
-- cursor and the rows always agree; the API reads it to tell the frontend when a transaction is indexed.
CREATE TABLE IF NOT EXISTS chain_cursors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(200) UNIQUE NOT NULL,
    block_number BIGINT NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- ============================================================================================ marketplace

-- A service listing a contractor offers (title, category, packages, gallery).
CREATE TABLE IF NOT EXISTS services (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    seller_id UUID NOT NULL REFERENCES users(id),
    title VARCHAR(120) NOT NULL,
    category_slug VARCHAR(80) NOT NULL,
    subcategory_slug VARCHAR(80) NOT NULL,
    description TEXT NOT NULL,
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    images JSONB NOT NULL DEFAULT '[]'::jsonb,       -- IPFS CIDs, first one is the cover
    -- [{"tier": "basic|standard|premium", "name", "description", "price_wei", "delivery_days", "revisions", "features": []}]
    packages JSONB NOT NULL DEFAULT '[]'::jsonb,
    faqs JSONB NOT NULL DEFAULT '[]'::jsonb,         -- [{"question", "answer"}]
    requirements TEXT NOT NULL DEFAULT '',           -- what the seller needs from the buyer to start
    status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',    -- ACTIVE | PAUSED
    min_price_wei NUMERIC(78, 0) NOT NULL DEFAULT 0, -- denormalised from packages for filtering and sorting
    min_delivery_days INT NOT NULL DEFAULT 1,
    rating_sum INT NOT NULL DEFAULT 0,
    rating_count INT NOT NULL DEFAULT 0,
    orders_completed INT NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_services_seller ON services(seller_id);
CREATE INDEX IF NOT EXISTS idx_services_category ON services(category_slug, subcategory_slug);

CREATE TABLE IF NOT EXISTS favorites (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_favorite UNIQUE (user_id, service_id)
);

-- An order is the off-chain side of an escrow agreement: who asked whom for what, the milestone plan both sides
-- agreed to, and (once the client funds the first milestone) the on-chain agreement it is linked to.
CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE,
    service_id UUID REFERENCES services(id) ON DELETE SET NULL,
    package_tier VARCHAR(20),
    client_id UUID NOT NULL REFERENCES users(id),
    contractor_id UUID NOT NULL REFERENCES users(id),
    initiated_by VARCHAR(12) NOT NULL,               -- client (request) | contractor (custom offer) | chain
    title VARCHAR(160) NOT NULL,
    requirements TEXT NOT NULL DEFAULT '',
    category_slug VARCHAR(80),
    court_key VARCHAR(40),
    chain_id BIGINT NOT NULL,
    arbitrator_address VARCHAR(42) NOT NULL,
    -- REQUESTED | OFFERED | ACCEPTED | ACTIVE | COMPLETED | DECLINED | CANCELLED
    status VARCHAR(20) NOT NULL DEFAULT 'REQUESTED',
    meta_evidence_cid VARCHAR(100),
    agreement_id UUID UNIQUE REFERENCES agreements(id) ON DELETE SET NULL,
    close_reason TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    accepted_at TIMESTAMP WITH TIME ZONE,
    started_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    closed_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id);
CREATE INDEX IF NOT EXISTS idx_orders_contractor ON orders(contractor_id);

-- The milestone plan. `position` is the on-chain milestone id once funded (milestones.milestone_index).
CREATE TABLE IF NOT EXISTS order_milestones (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    position INT NOT NULL,
    title VARCHAR(160) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount_wei NUMERIC(78, 0) NOT NULL,
    delivery_days INT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'AGREED',    -- PROPOSED | AGREED | DECLINED | WITHDRAWN
    proposed_by_id UUID REFERENCES users(id),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_order_milestone UNIQUE (order_id, position)
);

-- Off-chain activity on an order (requested, accepted, milestone proposed, revision requested, ...).
CREATE TABLE IF NOT EXISTS order_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    actor_id UUID REFERENCES users(id),
    type VARCHAR(40) NOT NULL,
    data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events(order_id);

-- Inbox. A direct conversation is unique per pair of users (user_a_id < user_b_id); an order has its own thread.
CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_a_id UUID NOT NULL REFERENCES users(id),
    user_b_id UUID NOT NULL REFERENCES users(id),
    order_id UUID UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
    service_id UUID REFERENCES services(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    last_message_at TIMESTAMP WITH TIME ZONE,
    a_last_read_at TIMESTAMP WITH TIME ZONE,
    b_last_read_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_conversations_direct ON conversations (user_a_id, user_b_id) WHERE order_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_conversations_user_b ON conversations(user_b_id);

CREATE TABLE IF NOT EXISTS messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    sender_id UUID REFERENCES users(id),             -- NULL for system messages
    kind VARCHAR(20) NOT NULL DEFAULT 'text',        -- text | offer | system
    body TEXT NOT NULL DEFAULT '',
    attachments JSONB NOT NULL DEFAULT '[]'::jsonb,  -- [{"cid", "filename", "content_type", "size_bytes"}]
    data JSONB NOT NULL DEFAULT '{}'::jsonb,         -- e.g. {"order_id": ...} for an offer
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    service_id UUID REFERENCES services(id) ON DELETE SET NULL,
    reviewer_id UUID NOT NULL REFERENCES users(id),
    reviewee_id UUID NOT NULL REFERENCES users(id),
    reviewer_role VARCHAR(12) NOT NULL,              -- client | contractor
    rating INT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_order_reviewer UNIQUE (order_id, reviewer_id),
    CONSTRAINT reviews_rating_range CHECK (rating >= 1 AND rating <= 5)
);

CREATE INDEX IF NOT EXISTS idx_reviews_reviewee ON reviews(reviewee_id);
CREATE INDEX IF NOT EXISTS idx_reviews_service ON reviews(service_id);

CREATE TABLE IF NOT EXISTS notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    type VARCHAR(40) NOT NULL,
    title VARCHAR(200) NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link VARCHAR(255),
    data JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- Set for notifications derived from chain events, so re-indexing a block never notifies twice.
    dedupe_key VARCHAR(200),
    read_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_notification_dedupe UNIQUE (user_id, dedupe_key)
);

CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, created_at);

-- ============================================================================================== Migrations
-- Columns added to tables that may already exist in a persistent database. Keep these idempotent.
ALTER TABLE users ADD COLUMN IF NOT EXISTS display_name VARCHAR(80);
ALTER TABLE users ADD COLUMN IF NOT EXISTS headline VARCHAR(140);
ALTER TABLE users ADD COLUMN IF NOT EXISTS bio TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS country VARCHAR(60);
ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_cid VARCHAR(100);
ALTER TABLE users ADD COLUMN IF NOT EXISTS website VARCHAR(255);
ALTER TABLE users ADD COLUMN IF NOT EXISTS languages JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE users ADD COLUMN IF NOT EXISTS skills JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE users ADD COLUMN IF NOT EXISTS education JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE users ADD COLUMN IF NOT EXISTS certifications JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_seller BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash VARCHAR(255);
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarded_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS demo_role VARCHAR(20);
ALTER TABLE milestones ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE disputes ADD COLUMN IF NOT EXISTS raised_by_id UUID REFERENCES users(id);
ALTER TABLE dispute_evidence ADD COLUMN IF NOT EXISTS anchored_tx_hash VARCHAR(66);
