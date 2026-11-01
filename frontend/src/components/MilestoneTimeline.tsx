import { formatEther, zeroHash } from "viem"
import { Link } from "react-router-dom"
import { ipfsGatewayLink } from "../config/env"
import { bytes32ToCidV0 } from "../lib/cid"
import { StateBadge } from "./StateBadge"
import type { MilestoneRow } from "../hooks/useEscrowContracts"

export function MilestoneTimeline({milestones}:{milestones:MilestoneRow[]}) {
    if (milestones.length === 0) return <p className="muted">no milestones yet</p>
    const now = BigInt(Math.floor(Date.now() / 1000))

    return(
        <ol className="timeline">
            {milestones.map((m) => {
                if (!m.loaded) {
                    return (
                        <li key={String(m.id)} className="timeline__item">
                            <strong>Milestone {String(m.id)}</strong>{' '}
                            <span className="muted">{m.error ? "failed to load" : "loading"}</span>
                        </li>
                    )
                }
                const cid = m.submissionIpfsHash !== zeroHash ? bytes32ToCidV0(m.submissionIpfsHash) : null
                const overdue = m.state === "Deposited" && m.deadline > 0n && m.deadline < now
                return (
                    <li key={String(m.id)} className={`timeline__item timeline__item--${m.state.toLowerCase()}`}>
                        <div className="timeline__head">
                            <strong>Milestone {String(m.id)}</strong>
                            <StateBadge state={m.state} />
                            {overdue && <span className="badge badge--overdue">Overdue</span>}
                        </div>
                        <dl className="details">
                            <dt>Escrowed</dt>
                            <dd>{formatEther(m.amount)} ETH</dd>
                            <dt>Deadline</dt>
                            <dd>{m.deadline > 0n ? new Date(Number(m.deadline) * 1000).toLocaleString() : '-'}</dd>
                            <dt>Deliverable</dt>
                            <dd>
                                {cid ? (
                                    <a href={ipfsGatewayLink(cid)} target="_blank" rel="noreferrer">ipfs://{cid}</a>
                                ) : (
                                    "Not submitted."
                                )}
                            </dd>
                            {m.disputeId > 0n && (
                                <>
                                    <dt>Dispute</dt>
                                    <dd>
                                        <Link to={`/disputes/${m.disputeId}`}>Dispute #{String(m.disputeId)}</Link>
                                    </dd>
                                </>
                            )}
                        </dl>
                    </li>
                )
            })}
        </ol>
    )
}