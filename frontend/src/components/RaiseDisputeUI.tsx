import { useEffect, useState, type FormEvent } from 'react'
import { useAccount, useSignMessage, useReadContract } from 'wagmi'
import { formatEther, zeroAddress } from 'viem'
import { useRaiseDispute, useAgreement } from '../hooks/useEscrowContracts'
import { env, ipfsGatewayLink } from '../config/env'
import { ensureSession } from '../lib/auth'
import {
    registerDisputeEvidence,
    uploadDisputeEvidence,
    type DisputeEvidenceSubmissionResponse,
    type IPFSUploadResponse,
} from '../lib/api'
import { TxStatus } from './TxStatus'

const isUint = (value: string) => /^\d+$/.test(value.trim())
type Upload = IPFSUploadResponse & {
    agreementId: bigint
    milestoneIndex: bigint
    title: string
    summary: string
}

const arbitratorAbi = [{
    type: 'function',
    name: 'arbitrationCost',
    stateMutability: 'view',
    inputs: [{ name: '_extraData', type: 'bytes' }],
    outputs: [{ name: 'fee', type: 'uint256' }],
}] as const

export function RaiseDisputeUI({ onDisputeRaised }: { onDisputeRaised?: () => void }) {
    const raise = useRaiseDispute()
    const { address, isConnected } = useAccount()
    const { signMessageAsync } = useSignMessage()
    const [agreementId, setAgreementId] = useState('')
    const [milestoneIndex, setMilestoneIndex] = useState('')
    const [title, setTitle] = useState('')
    const [evidenceSummary, setEvidenceSummary] = useState('')
    const [file, setFile] = useState<File | null>(null)

    const parsedAgreementId = isUint(agreementId) ? BigInt(agreementId) : undefined
    const { agreement, isLoading: agreementLoading, error: agreementError } = useAgreement(parsedAgreementId)
    const hasArbitrator = !!agreement && agreement.arbitrator.toLowerCase() !== zeroAddress
    const arbitrationCost = useReadContract({
        address: hasArbitrator ? agreement.arbitrator : undefined,
        abi: arbitratorAbi,
        functionName: 'arbitrationCost',
        args: hasArbitrator ? [agreement.arbitratorExtraData] : undefined,
        chainId: env.chain.id,
        query: { enabled: hasArbitrator },
    })

    // form stuff
    const [uploading, setUploading] = useState(false)
    const [uploadError, setUploadError] = useState<string | null>(null)
    const [upload, setUpload] = useState<Upload | null>(null)
    const [registeringEvidence, setRegisteringEvidence] = useState(false)
    const [evidenceRegistrationError, setEvidenceRegistrationError] = useState<string | null>(null)
    const [evidenceSubmission, setEvidenceSubmission] = useState<DisputeEvidenceSubmissionResponse | null>(null)

    useEffect(() => {
        if (raise.isSuccess && raise.disputeId !== undefined) onDisputeRaised?.()
    }, [raise.isSuccess, raise.disputeId, onDisputeRaised])

    async function onUpload(event: FormEvent) {
        event.preventDefault()
        if (!canUpload || !file || !address) return
        setUploading(true)
        setUploadError(null)
        setUpload(null)
        setEvidenceRegistrationError(null)
        setEvidenceSubmission(null)
        raise.reset()
        try {
          const ids = { agreementId: BigInt(agreementId), milestoneIndex: BigInt(milestoneIndex) }
          const token = await ensureSession(address, env.chain.id, signMessageAsync)
          const response = await uploadDisputeEvidence(
            {...ids, file },
            token
          )
          setUpload({
            ...response,
            ...ids,
            title: title.trim(),
            summary: evidenceSummary.trim(),
          })
        } catch (error) {
          setUploadError(error instanceof Error ? error.message : String(error))
        } finally {
          setUploading(false)
        }
    }

    const canUpload =
        !!address &&
        isUint(agreementId) &&
        isUint(milestoneIndex) &&
        !!title.trim() &&
        !!evidenceSummary.trim() &&
        !!file &&
        !uploading

    function onRecord() {
        if (!upload || arbitrationCost.data === undefined) return
        raise.raiseDispute(upload.agreementId, upload.milestoneIndex, arbitrationCost.data)
    }

    async function onRegisterEvidence() {
        if (!upload || !address || !agreement || raise.disputeId === undefined) return
        setRegisteringEvidence(true)
        setEvidenceRegistrationError(null)
        try {
            const token = await ensureSession(address, env.chain.id, signMessageAsync)
            const result = await registerDisputeEvidence(
                env.chain.id,
                agreement.arbitrator,
                raise.disputeId,
                { title: upload.title, summary: upload.summary, fileCid: upload.cid },
                token,
            )
            setEvidenceSubmission(result)
        } catch (error) {
            setEvidenceRegistrationError(error instanceof Error ? error.message : String(error))
        } finally {
            setRegisteringEvidence(false)
        }
    }

    // display dropdown content
    const [isRaiseDisputeDropdownToggleOn, setIsRaiseDisputeDropdownToggleOn] = useState(false)

    return <div>
        <section className="panel">
            <h2 onClick={() => setIsRaiseDisputeDropdownToggleOn(!isRaiseDisputeDropdownToggleOn)}>
                <span className='muted'>{isRaiseDisputeDropdownToggleOn ? '▲':'▼'} </span>
                Raise Dispute
            </h2>

            {/* Show options relevant to raising dispute only when toggle is on */}
            {isRaiseDisputeDropdownToggleOn ? <div>
                <form onSubmit={onUpload} className="form">
                    <label> Agreement ID
                        <input value={agreementId} onChange={(e) => setAgreementId(e.target.value.trim())} inputMode="numeric" />
                    </label>
                    <label> Milestone #
                        <input value={milestoneIndex} onChange={(e) => setMilestoneIndex(e.target.value.trim())} inputMode="numeric" />
                    </label>
                    {agreementLoading && <p className="muted">Loading agreement and arbitration fee…</p>}
                    {agreementError && (
                        <p className="status status--error" role="alert">
                            Could not load agreement: {agreementError.message}
                        </p>
                    )}
                    {agreement && !hasArbitrator && (
                        <p className="status status--error" role="alert">
                            This agreement has no assigned arbitrator.
                        </p>
                    )}
                    {hasArbitrator && arbitrationCost.isPending && (
                        <p className="muted">Loading arbitration fee…</p>
                    )}
                    {arbitrationCost.error && (
                        <p className="status status--error" role="alert">
                            Could not load arbitration fee: {arbitrationCost.error.message}
                        </p>
                    )}
                    {arbitrationCost.data !== undefined && (
                        <p className="muted">Arbitration fee: {formatEther(arbitrationCost.data)} ETH</p>
                    )}
                    {/* TODO: include selection feedback similar to payout UI */}
                    <label> Evidence title
                        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={255} />
                    </label>
                    <label> Dispute Evidence
                        <input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
                    </label>
                    <button type="submit" disabled={!canUpload}>
                        {uploading ? 'Uploading to IPFS…' : 'Upload to IPFS'}
                    </button>
                    {uploadError && (
                    <p className="status status--error" role="alert" data-testid="upload-error">
                        {uploadError}
                    </p>
                    )}
                    <label> Evidence summary
                        <textarea value={evidenceSummary} onChange={(e) => setEvidenceSummary(e.target.value)} maxLength={10000} rows={3} />
                    </label>
                </form>
                {upload && (
                    <div className="result" data-testid="upload-result">
                        <p>
                        Pinned to IPFS: <code data-testid="evidence-cid">{upload.cid}</code>{' '}
                        <a href={ipfsGatewayLink(upload.cid)} target="_blank" rel="noreferrer">
                            open
                        </a>
                        </p>
                        <button
                            type="button"
                            onClick={onRecord}
                            disabled={
                                !isConnected ||
                                arbitrationCost.data === undefined ||
                                arbitrationCost.isError ||
                                raise.isPending ||
                                raise.isConfirming ||
                                raise.isSuccess
                            }
                        >
                            {arbitrationCost.data === undefined
                                ? 'Waiting for arbitration fee…'
                                : `Raise dispute · pay ${formatEther(arbitrationCost.data)} ETH`}
                        </button>
                        {/* TODO: Include confirmation message with disputeID*/}
                        <TxStatus
                        testId="raise-dispute-status"
                        hash={raise.hash}
                        isPending={raise.isPending}
                        isConfirming={raise.isConfirming}
                        isSuccess={raise.isSuccess}
                        error={raise.error}
                        successMessage="Dispute raised on-chain"
                        />
                        {raise.isSuccess && raise.disputeId !== undefined && !evidenceSubmission && (
                            <div>
                                <button
                                    type="button"
                                    onClick={onRegisterEvidence}
                                    disabled={registeringEvidence || !isConnected || !agreement}
                                >
                                    {registeringEvidence ? 'Submitting evidence…' : 'Submit evidence to dispute'}
                                </button>
                                {evidenceRegistrationError && (
                                    <p className="status status--error" role="alert">
                                        {evidenceRegistrationError}
                                    </p>
                                )}
                            </div>
                        )}
                        {evidenceSubmission && (
                            <p className="status" role="status">
                                Evidence submitted to dispute #{raise.disputeId?.toString()}.
                            </p>
                        )}
                    </div>
                )}
            </div> : <div/>}
        </section>

    </div>
}
