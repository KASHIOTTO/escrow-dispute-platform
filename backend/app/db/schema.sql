-- Off-chain relational schema (PostgreSQL 15). Source of truth for backend/app/db/models.py.
-- Mounted into the Postgres container at /docker-entrypoint-initdb.d, so it runs on first boot.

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
    title VARCHAR(255) NOT NULL,
    terms_ipfs_hash VARCHAR(68) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_chain_agreement UNIQUE (chain_id, onchain_agreement_id)
);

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

CREATE TABLE IF NOT EXISTS disputes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    milestone_id UUID UNIQUE NOT NULL REFERENCES milestones(id),
    arbitrator_dispute_id NUMERIC(78, 0) UNIQUE,
    current_round INT NOT NULL DEFAULT 1,
    state VARCHAR(30) NOT NULL DEFAULT 'WAITING',
    winning_ruling INT DEFAULT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dispute_evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_id UUID NOT NULL REFERENCES disputes(id),
    submitter_id UUID NOT NULL REFERENCES users(id),
    ipfs_hash VARCHAR(68) NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    submitted_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS voting_rounds (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_id UUID NOT NULL REFERENCES disputes(id),
    round_index INT NOT NULL,
    drawn_juror_count INT NOT NULL,
    commit_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    reveal_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    appealed BOOLEAN DEFAULT FALSE,
    CONSTRAINT unique_dispute_round UNIQUE (dispute_id, round_index)
);
