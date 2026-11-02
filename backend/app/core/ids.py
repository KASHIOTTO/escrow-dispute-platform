"""Deterministic off-chain UUIDs for on-chain agreements and milestones.

The REST API (spec: /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit) is
keyed by UUIDs, while the contract uses uint256 counters. Deriving UUIDv5s from
(chain id, escrow address, on-chain ids) lets the frontend address a milestone before the
indexer has seen it, and lets the indexer create rows under the same ids.
The frontend mirror of this module is frontend/src/lib/ids.ts — keep both in sync.
"""
import uuid

ESCROW_ID_NAMESPACE = uuid.UUID("8f0c3d9e-2b7a-4c1e-9a55-6f3e1d2c4b70")


def agreement_uuid(chain_id: int, escrow_address: str, onchain_agreement_id: int) -> uuid.UUID:
    return uuid.uuid5(ESCROW_ID_NAMESPACE, f"{chain_id}:{escrow_address.lower()}:agreement:{onchain_agreement_id}")


def milestone_uuid(chain_id: int, escrow_address: str, onchain_agreement_id: int, milestone_index: int) -> uuid.UUID:
    return uuid.uuid5(
        ESCROW_ID_NAMESPACE,
        f"{chain_id}:{escrow_address.lower()}:milestone:{onchain_agreement_id}:{milestone_index}",
    )


def dispute_uuid(chain_id: int, arbitrator_address: str, arbitrator_dispute_id: int) -> uuid.UUID:
    """Deterministic id for an arbitrator's dispute (the court numbers disputes, not the escrow)."""
    return uuid.uuid5(
        ESCROW_ID_NAMESPACE,
        f"{chain_id}:{arbitrator_address.lower()}:dispute:{arbitrator_dispute_id}",
    )