import { useEffect, useState } from "react"
import { useParams } from "react-router-dom"
import { useAccount, useSignMessage } from "wagmi"
import { useDispute, useAgreement, useMilestone } from "../hooks/useEscrowContracts"
import { formatEther, zeroAddress, zeroHash } from "viem"
import { bytes32ToCidV0 } from "../lib/cid"
import { env, ipfsGatewayLink } from "../config/env"
import { getDisputeDetail, getDisputeEvidence, type DisputeDetail, type DisputeEvidence } from "../lib/api"
import { ensureSession } from "../lib/auth"

const same = (a?: string, b?: string) => !!a && !!b && a.toLowerCase() === b.toLowerCase()
const UINT256_MAX = (1n << 256n) - 1n

function parseDisputeId(value?: string): bigint | undefined {
    if (!value || !/^\d+$/.test(value)) return undefined
    const id = BigInt(value)
    return id <= UINT256_MAX ? id : undefined
}

function displayNonDisputeContent(msg: string, isError = true){
    return <section className="panel">
        <p className={isError?"status status--error":'muted'}>{`${msg}`}</p>
    </section>
}

export function DisputePage() {
    const {disputeId} = useParams<{disputeId: string}>()
    const parsedDisputeId = parseDisputeId(disputeId)
    const { agreementId, milestoneId, isLoading, error, isNotFound } = useDispute(parsedDisputeId)
    const {address} = useAccount()
    const {signMessageAsync} = useSignMessage()
    const {agreement, isLoading: agIsLoading, error: agError} = useAgreement(agreementId)
    const {
        milestone,
        isLoading: milestoneIsLoading,
        error: readError,
    } = useMilestone(agreementId, milestoneId)
    const cid = milestone && milestone.submissionIpfsHash !== zeroHash
        ? bytes32ToCidV0(milestone.submissionIpfsHash)
        : null
    const role = agreement
        ? same(address, agreement.client)
            ? 'You are the client'
            : same(address, agreement.contractor)
                ? 'You are the contractor'
                : null
        : null
    const [evidence, setEvidence] = useState<DisputeEvidence[]>([])
    const [evidenceLoading, setEvidenceLoading] = useState(false)
    const [evidenceError, setEvidenceError] = useState<string | null>(null)
    const [courtDetail, setCourtDetail] = useState<DisputeDetail | null>(null)
    const [courtDetailLoading, setCourtDetailLoading] = useState(false)
    const [courtDetailError, setCourtDetailError] = useState<string | null>(null)

    useEffect(() => {
        const arbitratorAddress = agreement?.arbitrator
        if (
            !address ||
            parsedDisputeId === undefined ||
            !arbitratorAddress ||
            arbitratorAddress.toLowerCase() === zeroAddress
        ) {
            setEvidence([])
            setEvidenceError(null)
            setEvidenceLoading(false)
            setCourtDetail(null)
            setCourtDetailError(null)
            setCourtDetailLoading(false)
            return
        }
        const walletAddress = address
        const courtAddress = arbitratorAddress
        const courtDisputeId = parsedDisputeId

        let cancelled = false
        setEvidenceLoading(true)
        setEvidenceError(null)
        setCourtDetailLoading(true)
        setCourtDetailError(null)

        async function loadEvidence() {
            try {
                const token = await ensureSession(walletAddress, env.chain.id, signMessageAsync)
                const [items, detail] = await Promise.all([
                    getDisputeEvidence(env.chain.id, courtAddress, courtDisputeId, token),
                    getDisputeDetail(env.chain.id, courtAddress, courtDisputeId, token),
                ])
                if (!cancelled) {
                    setEvidence(items)
                    setCourtDetail(detail)
                }
            } catch (cause) {
                if (!cancelled) {
                    const message = cause instanceof Error ? cause.message : String(cause)
                    setEvidenceError(message)
                    setCourtDetailError(message)
                }
            } finally {
                if (!cancelled) {
                    setEvidenceLoading(false)
                    setCourtDetailLoading(false)
                }
            }
        }

        void loadEvidence()
        return () => {
            cancelled = true
        }
    }, [address, agreement?.arbitrator, parsedDisputeId, signMessageAsync])

    const rulingLabel = (ruling: number | null) => {
        if (ruling === 1) return "Client wins"
        if (ruling === 2) return "Contractor wins"
        if (ruling === 3) return "Split"
        return "Not finalized"
    }

    const formatDate = (value: string | null) =>
        value ? new Date(value).toLocaleString() : "—"

    if (parsedDisputeId === undefined)
        return displayNonDisputeContent('Invalid dispute ID.')
    if (isLoading) return displayNonDisputeContent('Loading dispute…', false)
    if (error) 
        return displayNonDisputeContent((error.message)?error.message:'An error occured.')
    if (isNotFound) return displayNonDisputeContent('Dispute not found.')
    if (agIsLoading || agreementId === undefined || milestoneId === undefined)
        return displayNonDisputeContent('Loading agreement…', false)
    if (agError || !agreement || agreement.client === '0x0000000000000000000000000000000000000000') {
        return displayNonDisputeContent("Agreement couldn't be found.")
    }
    if (milestoneIsLoading)
        return displayNonDisputeContent('Loading milestone…', false)

    return (
        <section className="panel">
            <h2>Dispute #{disputeId}</h2>
            {role && <p className="muted">{role}</p>}
            <dl className="details">
                <dt>Agreement ID</dt><dd><code>{`${agreementId}`}</code></dd>
                <dt>Milestone ID</dt><dd>{`${milestoneId}`}</dd>
            </dl>
            <h3>Milestone Details</h3>
            {(readError || milestone==undefined)? <p className="status status--error">
                {`${readError!=null?readError.message:"Couldn't obtain milestone information."}`}
            </p>
            :<dl className="details">
                <dt>Status</dt><dd>{`${milestone.state}`}</dd>
                <dt>Escrowed</dt><dd>{`${formatEther(milestone?.amount)}`} ETH</dd>
                <dt>Deadline</dt><dd>
                    {milestone.deadline > 0n ? new Date(Number(milestone.deadline) * 1000).toLocaleString() : '-'}
                </dd>
                <dt>Deliverable</dt><dd>
                    {cid ? (
                        <a href={ipfsGatewayLink(cid)} target="_blank" rel="noreferrer">ipfs://{cid}</a>
                    ) : (
                        "Not submitted."
                    )}
                </dd>
            </dl>}
            <h3>Dispute Evidence</h3>
            {!address ? <p className="muted">Connect your wallet to view dispute evidence.</p>
            : evidenceLoading ? <p className="muted">Loading evidence…</p>
            : evidenceError ? <p className="status status--error" role="alert">{evidenceError}</p>
            : evidence.length === 0 ? <p className="muted">No evidence has been submitted for this dispute.</p>
            : evidence.map((item) => (
                <dl className="details" key={item.id}>
                    <dt>Evidence title</dt><dd>{item.title}</dd>
                    <dt>File</dt><dd>
                        <a href={ipfsGatewayLink(item.file_cid)} target="_blank" rel="noreferrer">
                            {item.file_cid}
                        </a>
                    </dd>
                    <dt>Summary</dt><dd>{item.description}</dd>
                    <dt>Submitted by</dt><dd>{item.submitter_role} · <code>{item.submitted_by}</code></dd>
                    {item.submitted_at && (
                        <>
                            <dt>Submitted at</dt><dd>{new Date(item.submitted_at).toLocaleString()}</dd>
                        </>
                    )}
                </dl>
            ))}
            <h3>Court Information</h3>
            {!address ? <p className="muted">Connect your wallet to view court information.</p>
            : courtDetailLoading ? <p className="muted">Loading court information…</p>
            : courtDetailError ? <p className="status status--error" role="alert">{courtDetailError}</p>
            : !courtDetail ? <p className="muted">Court information is not available yet.</p>
            : <>
                <dl className="details">
                    <dt>Phase</dt><dd>{courtDetail.state}</dd>
                    <dt>Current round</dt><dd>{courtDetail.current_round + 1}</dd>
                    <dt>Phase deadline</dt><dd>{formatDate(courtDetail.phase_deadline)}</dd>
                    <dt>Ruling</dt><dd>{rulingLabel(courtDetail.winning_ruling)}</dd>
                </dl>
            </>}
            <h3>Parties Involved</h3>
            {agIsLoading?<p className="muted">Loading agreement...</p>
            :<dl className="details">
                <dt>Client</dt><dd><code>{agreement.client}</code></dd>
                <dt>Contractor</dt><dd><code>{agreement.contractor}</code></dd>
                <dt>Arbitrator</dt><dd><code>{agreement.arbitrator}</code></dd>
            </dl>}
        </section>
    )
}
