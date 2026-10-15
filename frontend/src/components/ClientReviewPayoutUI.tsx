import { useEffect, useState } from 'react'
import { formatEther, zeroHash } from 'viem'
import { useAccount } from 'wagmi'
import { ipfsGatewayLink } from '../config/env'
import { useAgreement, useApproveMilestone, useMilestone } from '../hooks/useEscrowContracts'
import { bytes32ToCidV0 } from '../lib/cid'
import { TxStatus } from './TxStatus'

const toUint = (value: string) => (/^\d+$/.test(value.trim()) ? BigInt(value.trim()) : undefined)

/** Client review: inspect the IPFS evidence for a submitted milestone and release the escrow in one click. */
export function ClientReviewPayoutUI() {
  const { address } = useAccount()
  const [agreementInput, setAgreementInput] = useState('')
  const [milestoneInput, setMilestoneInput] = useState('1')
  const agreementId = toUint(agreementInput)
  const milestoneId = toUint(milestoneInput)

  const { agreement } = useAgreement(agreementId)
  const { milestone, refetch, error: readError } = useMilestone(agreementId, milestoneId)
  const approve = useApproveMilestone()

  useEffect(() => {
    if (approve.isSuccess) void refetch()
  }, [approve.isSuccess, refetch])

  const cid =
    milestone && milestone.submissionIpfsHash !== zeroHash ? bytes32ToCidV0(milestone.submissionIpfsHash) : null
  const isClient = !!address && !!agreement && agreement.client.toLowerCase() === address.toLowerCase()
  const canApprove = milestone?.state === 'Submitted' && isClient && !approve.isPending && !approve.isConfirming

  return (
    <section className="panel" aria-labelledby="review-heading">
      <h2 id="review-heading">Client · Review &amp; release payout</h2>
      <div className="form">
        <label>
          Agreement ID
          <input value={agreementInput} onChange={(e) => setAgreementInput(e.target.value)} inputMode="numeric" />
        </label>
        <label>
          Milestone #
          <input value={milestoneInput} onChange={(e) => setMilestoneInput(e.target.value)} inputMode="numeric" />
        </label>
        <button type="button" className="secondary" disabled={milestoneId === undefined} onClick={() => void refetch()}>
          Refresh
        </button>
      </div>

      {readError && <p className="status status--error">{readError.message}</p>}
      {milestone && (
        <dl className="details" data-testid="milestone-details">
          <dt>State</dt>
          <dd data-testid="milestone-state">{milestone.state}</dd>
          <dt>Escrowed</dt>
          <dd data-testid="milestone-amount">{formatEther(milestone.amount)} ETH</dd>
          <dt>Deadline</dt>
          <dd>{milestone.deadline > 0n ? new Date(Number(milestone.deadline) * 1000).toLocaleString() : '—'}</dd>
          <dt>Contractor</dt>
          <dd>
            <code>{agreement?.contractor ?? '…'}</code>
          </dd>
          <dt>Evidence</dt>
          <dd>
            {cid ? (
              <a data-testid="evidence-link" href={ipfsGatewayLink(cid)} target="_blank" rel="noreferrer">
                ipfs://{cid}
              </a>
            ) : (
              'No deliverable submitted yet'
            )}
          </dd>
        </dl>
      )}

      {milestone && !isClient && agreement && (
        <p className="muted">Connect the client wallet ({agreement.client}) to approve this milestone.</p>
      )}
      <button type="button" disabled={!canApprove} onClick={() => approve.approveMilestone(agreementId!, milestoneId!)}>
        Approve &amp; release payout
      </button>
      <TxStatus
        testId="approve-status"
        hash={approve.hash}
        isPending={approve.isPending}
        isConfirming={approve.isConfirming}
        isSuccess={approve.isSuccess}
        error={approve.error}
        successMessage={`Payout of ${milestone ? formatEther(milestone.amount) : ''} ETH released to the contractor`}
      />
    </section>
  )
}
