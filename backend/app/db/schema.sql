-- Off-chain relational schema (PostgreSQL 15). Source of truth for backend/app/db/models.py.
-- Mounted into the Postgres container at /docker-entrypoint-initdb.d, so it runs on first boot.
-- After changing this file, recreate the dev database: docker compose down -v && docker compose up.

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    wallet_address VARCHAR(42) UNIQUE NOT NULL,
    username VARCHAR(50),
    email VARCHAR(255),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_users_wallet ON users(wallet_address);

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
    submitted_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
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
