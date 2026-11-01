import { useParams } from "react-router-dom"
import { useAccount } from "wagmi"
import { MilestoneTimeline } from "../components/MilestoneTimeline"
import { useAgreement, useMilestones } from "../hooks/useEscrowContracts"

const same = (a?: string, b?: string) => !!a && !!b && a.toLowerCase() === b.toLowerCase()

export function AgreementPage() {
    const {agreementId: param} = useParams<{agreementId: string}>()
    const agreementId = param && /^\d+$/.test(param) ? BigInt(param) : undefined
    const {address} = useAccount()
    const {agreement, isLoading, error} = useAgreement(agreementId)
    const {milestones, refetch} = useMilestones(agreementId, agreement?.milestoneCount)

    if (agreementId === undefined) return <p className="status status--error">Invalid agreement ID.</p>
    if (isLoading) return <p className="muted">Loading agreement.</p>
    if (error || !agreement || agreement.client === '0x0000000000000000000000000000000000000000') {
        return <p className="status status--error">Agreement #{param} couldn't be found.</p>
    }

    const role = same(address, agreement.client) ? 'You are the client' : same(address, agreement.contractor) ? 'You are the contractor' : null

    return (
        <section className="panel">
            <h2>Agreement #{param}</h2>
            {role && <p className="muted">{role}</p>}
            <dl className="details">
                <dt>Client</dt><dd><code>{agreement.client}</code></dd>
                <dt>Contractor</dt><dd><code>{agreement.contractor}</code></dd>
                <dt>Arbitrator</dt><dd><code>{agreement.arbitrator}</code></dd>
                <dt>Milestones</dt><dd>{String(agreement.milestoneCount)}</dd>
            </dl>
            <h3>Milestone timeline</h3>
            <button type="button" className="secondary" onClick={() => void refetch()}>Refresh</button>
            <MilestoneTimeline milestones={milestones} />
        </section>
    )
}