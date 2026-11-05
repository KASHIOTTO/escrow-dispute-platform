import { useEffect, useState } from 'react'
import { useAccount, useReadContract, useWaitForTransactionReceipt, useWriteContract } from 'wagmi'
import { formatEther, zeroAddress } from 'viem'
import { env } from '../config/env'
import { useAgreement, useDispute } from '../hooks/useEscrowContracts'
import { TxStatus } from './TxStatus'

const UINT256_MAX = (1n << 256n) - 1n
const APPEAL_PHASE = 3
const LAST_ROUND = 3n

function parseDisputeId(value: string): bigint | undefined {
  if (!/^\d+$/.test(value.trim())) return undefined
  const id = BigInt(value.trim())
  return id <= UINT256_MAX ? id : undefined
}

const courtAbi = [
  {
    type: 'function',
    name: 'appeal',
    stateMutability: 'payable',
    inputs: [
      { name: 'disputeID', type: 'uint256' },
      { name: '_extraData', type: 'bytes' },
    ],
    outputs: [],
  },
  {
    type: 'function',
    name: 'getAppealCost',
    stateMutability: 'view',
    inputs: [{ name: 'disputeID', type: 'uint256' }],
    outputs: [{ name: '', type: 'uint256' }],
  },
  {
    type: 'function',
    name: 'getDispute',
    stateMutability: 'view',
    inputs: [{ name: 'disputeID', type: 'uint256' }],
    outputs: [
      { name: 'arbitrable', type: 'address' },
      { name: 'choices', type: 'uint256' },
      { name: 'currentRound', type: 'uint256' },
      { name: 'finalRuling', type: 'uint256' },
      { name: 'closed', type: 'bool' },
    ],
  },
  {
    type: 'function',
    name: 'currentPhase',
    stateMutability: 'view',
    inputs: [{ name: 'disputeID', type: 'uint256' }],
    outputs: [
      { name: 'phase', type: 'uint8' },
      { name: 'round', type: 'uint256' },
      { name: 'deadline', type: 'uint256' },
    ],
  },
] as const

export function AppealDisputeUI() {
  const { isConnected } = useAccount()
  const [disputeIdInput, setDisputeIdInput] = useState('')
  const [isOpen, setIsOpen] = useState(false)
  const [nowSeconds, setNowSeconds] = useState(() => BigInt(Math.floor(Date.now() / 1000)))
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNowSeconds(BigInt(Math.floor(Date.now() / 1000)))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])

  const disputeId = parseDisputeId(disputeIdInput)
  const disputeMapping = useDispute(disputeId)
  const { agreement, isLoading: agreementLoading, error: agreementError } =
    useAgreement(disputeMapping.agreementId)
  const arbitratorAddress = agreement?.arbitrator
  const hasArbitrator = !!arbitratorAddress && arbitratorAddress.toLowerCase() !== zeroAddress
  const canReadCourt = disputeId !== undefined && hasArbitrator && !disputeMapping.isNotFound

  const appealCost = useReadContract({
    address: hasArbitrator ? arbitratorAddress : undefined,
    abi: courtAbi,
    functionName: 'getAppealCost',
    args: canReadCourt ? [disputeId] : undefined,
    chainId: env.chain.id,
    query: { enabled: canReadCourt },
  })
  const courtDispute = useReadContract({
    address: hasArbitrator ? arbitratorAddress : undefined,
    abi: courtAbi,
    functionName: 'getDispute',
    args: canReadCourt ? [disputeId] : undefined,
    chainId: env.chain.id,
    query: { enabled: canReadCourt },
  })
  const phaseQuery = useReadContract({
    address: hasArbitrator ? arbitratorAddress : undefined,
    abi: courtAbi,
    functionName: 'currentPhase',
    args: canReadCourt ? [disputeId] : undefined,
    chainId: env.chain.id,
    query: { enabled: canReadCourt },
  })

  const { writeContract, data: hash, isPending, error: writeError, reset } = useWriteContract()
  const receiptQuery = useWaitForTransactionReceipt({ hash, chainId: env.chain.id })
  const isConfirming = receiptQuery.isLoading
  const isSuccess = receiptQuery.data?.status === 'success'
  const error = writeError ?? receiptQuery.error ??
    (receiptQuery.data?.status === 'reverted' ? new Error('Appeal transaction reverted') : null)

  const currentRound = courtDispute.data?.[2]
  const isClosed = courtDispute.data?.[4] ?? false
  const phase = phaseQuery.data?.[0]
  const appealDeadline = phaseQuery.data?.[2]
  const appealWindowOpen =
    phase === APPEAL_PHASE &&
    appealDeadline !== undefined &&
    nowSeconds <= appealDeadline
  const isLastRound = currentRound !== undefined && currentRound >= LAST_ROUND
  const readsLoading = disputeMapping.isLoading || agreementLoading ||
    (canReadCourt && (appealCost.isLoading || courtDispute.isLoading || phaseQuery.isLoading))
  const canAppeal =
    isConnected &&
    canReadCourt &&
    appealCost.data !== undefined &&
    currentRound !== undefined &&
    !isClosed &&
    !isLastRound &&
    appealWindowOpen &&
    !isPending &&
    !isConfirming &&
    !isSuccess

  function onAppeal() {
    if (!canAppeal || disputeId === undefined || !arbitratorAddress || appealCost.data === undefined) return
    writeContract({
      address: arbitratorAddress,
      abi: courtAbi,
      functionName: 'appeal',
      args: [disputeId, '0x'],
      value: appealCost.data,
      chainId: env.chain.id,
    })
  }

  function onChangeDisputeId(value: string) {
    setDisputeIdInput(value)
    reset()
  }

  return (
    <section className="panel">
      <h2
        className="disclosure"
        aria-expanded={isOpen}
        onClick={() => setIsOpen((open) => !open)}
      >
        <span className="muted">{isOpen ? '▲' : '▼'} </span>
        Appeal a dispute
      </h2>
      {isOpen && (
        <div className="form">
          <label>
            Escrow dispute ID
            <input
              value={disputeIdInput}
              onChange={(event) => onChangeDisputeId(event.target.value)}
              inputMode="numeric"
            />
          </label>

          {disputeIdInput && disputeId === undefined && (
            <p className="status status--error" role="alert">Enter a valid uint256 dispute ID.</p>
          )}
          {readsLoading && <p className="muted">Loading dispute and appeal information…</p>}
          {disputeMapping.error && (
            <p className="status status--error" role="alert">{disputeMapping.error.message}</p>
          )}
          {disputeId !== undefined && disputeMapping.isNotFound && (
            <p className="status status--error" role="alert">Dispute not found in this escrow.</p>
          )}
          {agreementError && (
            <p className="status status--error" role="alert">{agreementError.message}</p>
          )}
          {!(disputeId !== undefined && disputeMapping.isNotFound) && agreement && !hasArbitrator && (
            <p className="status status--error" role="alert">This agreement has no arbitrator configured.</p>
          )}
          {canReadCourt && (appealCost.error || courtDispute.error || phaseQuery.error) && (
            <p className="status status--error" role="alert">
              {(appealCost.error ?? courtDispute.error ?? phaseQuery.error)?.message}
            </p>
          )}
          {canReadCourt && !readsLoading && !appealCost.error && !courtDispute.error && !phaseQuery.error && (
            <>
              <p className="muted">
                Agreement #{disputeMapping.agreementId?.toString()} · milestone #{disputeMapping.milestoneId?.toString()}
              </p>
              {appealCost.data !== undefined && (
                <p className="muted">Appeal fee: {formatEther(appealCost.data)} ETH</p>
              )}
              {isClosed && <p className="muted">This dispute is closed.</p>}
              {!isClosed && isLastRound && <p className="muted">The final round cannot be appealed.</p>}
              {!isClosed && !isLastRound && !appealWindowOpen && (
                <p className="muted">
                  Appeals are available only during the court’s appeal window
                  {appealDeadline !== undefined
                    ? ` (deadline ${new Date(Number(appealDeadline) * 1000).toLocaleString()}).`
                    : '.'}
                </p>
              )}
              <button type="button" onClick={onAppeal} disabled={!canAppeal}>
                {isPending
                  ? 'Confirm appeal in your wallet…'
                  : isConfirming
                    ? 'Waiting for appeal confirmation…'
                    : appealCost.data === undefined
                      ? 'Loading appeal fee…'
                      : `Appeal · pay ${formatEther(appealCost.data)} ETH`}
              </button>
              <TxStatus
                testId="appeal-dispute-status"
                hash={hash}
                isPending={isPending}
                isConfirming={isConfirming}
                isSuccess={isSuccess}
                error={error}
                successMessage="Appeal submitted to the court"
              />
            </>
          )}
        </div>
      )}
    </section>
  )
}
