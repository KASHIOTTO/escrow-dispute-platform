import { useState, type FormEvent } from 'react'
import { useAccount, useSignMessage, useReadContract } from 'wagmi'
import { formatEther, zeroAddress } from 'viem'
import { useRaiseDispute, useAgreement } from '../hooks/useEscrowContracts'
import { env, ipfsGatewayLink } from '../config/env'
import { ensureSession } from '../lib/auth'
import { uploadDisputeEvidence, type IPFSUploadResponse } from '../lib/api'
import { TxStatus } from './TxStatus'

const isUint = (value: string) => /^\d+$/.test(value.trim())
type Upload = IPFSUploadResponse & { agreementId: bigint; milestoneIndex: bigint }

const arbitratorAbi = [{
    type: 'function',
    name: 'arbitrationCost',
    stateMutability: 'view',
    inputs: [{ name: '_extraData', type: 'bytes' }],
    outputs: [{ name: 'fee', type: 'uint256' }],
}] as const

// TODO: i need to include appeals as well...

export function RaiseDisputeUI() {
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

    async function onUpload(event: FormEvent) {
        event.preventDefault()
        if (!canUpload || !file || !address) return
        setUploading(true)
        setUploadError(null)
        setUpload(null)
        raise.reset()
        try {
          const ids = { agreementId: BigInt(agreementId), milestoneIndex: BigInt(milestoneIndex) }
          const token = await ensureSession(address, env.chain.id, signMessageAsync)
          const response = await uploadDisputeEvidence(
            {...ids, file },
            token
          )
          setUpload({ ...response, ...ids })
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

    // display dropdown/disclosure content
    const [isDisclosureToggleOn, setIsDisclosureToggleOn] = useState(false)

    return <div>
        
        <h2 onClick={() => setIsDisclosureToggleOn(!isDisclosureToggleOn)}>
            <span className='muted'>{isDisclosureToggleOn ? '▲':'▼'} </span>
            Raise Dispute
        </h2>

        {/* Show options relevant to raising dispute only when toggle is on */}
        {isDisclosureToggleOn ? <div>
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
                <label> Dispute title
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
                </div>
            )}
        </div> : <div/>}

    </div>
}
