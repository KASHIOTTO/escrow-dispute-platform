import { useState, type FormEvent } from 'react'
import { useAccount, useSignMessage } from 'wagmi'
import { env, ipfsGatewayLink } from '../config/env'
import { useSubmitMilestone } from '../hooks/useEscrowContracts'
import { submitDeliverable, type SubmissionResponse } from '../lib/api'
import { ensureSession } from '../lib/auth'
import { cidV0ToBytes32 } from '../lib/cid'
import { TxStatus } from './TxStatus'

const isUint = (value: string) => /^\d+$/.test(value.trim())

type Upload = SubmissionResponse & { cid: string; agreementId: bigint; milestoneIndex: bigint }

/** Contractor flow: upload the deliverable through the FastAPI IPFS proxy, then anchor its CID on-chain. */
export function ContractorSubmissionInterface() {
  const { address, isConnected } = useAccount()
  const { signMessageAsync } = useSignMessage()
  const [agreementId, setAgreementId] = useState('')
  const [milestoneIndex, setMilestoneIndex] = useState('1')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [file, setFile] = useState<File | null>(null)

  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [upload, setUpload] = useState<Upload | null>(null)

  const submit = useSubmitMilestone()

  const canUpload =
    !!address &&
    isUint(agreementId) &&
    isUint(milestoneIndex) &&
    !!title.trim() &&
    !!description.trim() &&
    !!file &&
    !uploading

  async function onUpload(event: FormEvent) {
    event.preventDefault()
    if (!canUpload || !file || !address) return
    setUploading(true)
    setUploadError(null)
    setUpload(null)
    submit.reset()
    try {
      const ids = { agreementId: BigInt(agreementId), milestoneIndex: BigInt(milestoneIndex) }
      // The API only accepts deliverables from the agreement's contractor: sign in (one signature) if needed.
      const token = await ensureSession(address, env.chain.id, signMessageAsync)
      const response = await submitDeliverable(
        { ...ids, title: title.trim(), description: description.trim(), file },
        token,
      )    
      setUpload({ ...response, ...ids })
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : String(error))
    } finally {
      setUploading(false)
    }
  }

  let onChainDigestError: string | null = null
  let onChainDigest: `0x${string}` | null = null
  if (upload) {
    try {
      onChainDigest = cidV0ToBytes32(upload.cid)
    } catch (error) {
      onChainDigestError = (error as Error).message
    }
  }

  function onRecord() {
    if (!upload || !onChainDigest) return
    submit.submitMilestone(upload.agreementId, upload.milestoneIndex, onChainDigest)
  }

  return (
    <section className="panel" aria-labelledby="contractor-heading">
      <h2 id="contractor-heading">Contractor · Submit a deliverable</h2>

      <form onSubmit={onUpload} className="form">
        <label>
          Agreement ID
          <input value={agreementId} onChange={(e) => setAgreementId(e.target.value.trim())} inputMode="numeric" />
        </label>
        <label>
          Milestone #
          <input value={milestoneIndex} onChange={(e) => setMilestoneIndex(e.target.value.trim())} inputMode="numeric" />
        </label>
        <label>
          Submission title
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={255} />
        </label>
        <label>
          Deliverable description
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={5000} rows={3} />
        </label>
        <label>
          Deliverable file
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
      </form>

      {upload && (
        <div className="result" data-testid="upload-result">
          <p>
            Pinned to IPFS: <code data-testid="deliverable-cid">{upload.cid}</code>{' '}
            <a href={ipfsGatewayLink(upload.cid)} target="_blank" rel="noreferrer">
              open
            </a>
          </p>
          <p className="muted">
            Milestone {upload.milestone_id} · {upload.status} · {new Date(upload.submitted_at).toLocaleString()}
          </p>
          {onChainDigestError ? (
            <p className="status status--error">{onChainDigestError}</p>
          ) : (
            <button
              type="button"
              onClick={onRecord}
              disabled={!isConnected || submit.isPending || submit.isConfirming || submit.isSuccess}
            >
              Record submission on-chain
            </button>
          )}
          <TxStatus
            testId="submit-milestone-status"
            hash={submit.hash}
            isPending={submit.isPending}
            isConfirming={submit.isConfirming}
            isSuccess={submit.isSuccess}
            error={submit.error}
            successMessage="Submission recorded on-chain; the client can now review and release payment"
          />
        </div>
      )}
    </section>
  )
}
