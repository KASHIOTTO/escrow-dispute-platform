import { useCallback, useEffect, useMemo, useState } from 'react'
import { parseEventLogs, type Address, type Hex } from 'viem'
import { usePublicClient, useReadContract, useReadContracts, useWaitForTransactionReceipt, useWriteContract } from 'wagmi'
import { milestoneEscrowAbi } from '../abis/MilestoneEscrow'
import { env } from '../config/env'

/** Mirrors MilestoneEscrow.MilestoneState (enum index -> name). */
export const MILESTONE_STATES = [
  'Initialized',
  'Deposited',
  'Submitted',
  'Approved',
  'Disputed',
  'Resolved',
  'Refunded',
] as const
export type MilestoneStateName = (typeof MILESTONE_STATES)[number]

const escrow = { address: env.escrowAddress, abi: milestoneEscrowAbi, chainId: env.chain.id } as const

/** useWriteContract + useWaitForTransactionReceipt, collapsed into one lifecycle. */
function useEscrowTransaction() {
  const { writeContract, data: hash, isPending, error: writeError, reset } = useWriteContract()
  const {
    data: receipt,
    isLoading: isConfirming,
    error: receiptError,
  } = useWaitForTransactionReceipt({ hash, chainId: env.chain.id })

  const reverted = receipt?.status === 'reverted'
  return {
    writeContract,
    reset,
    hash,
    receipt,
    isPending, // waiting for the wallet signature
    isConfirming, // signed, waiting to be mined
    isSuccess: receipt?.status === 'success',
    error: writeError ?? receiptError ?? (reverted ? new Error('Transaction reverted') : null),
  }
}

export function useCreateAgreement() {
  const tx = useEscrowTransaction()
  const { writeContract } = tx

  const createAgreement = useCallback(
    (contractor: Address, arbitrator: Address, extraData: Hex = '0x') =>
      writeContract({ ...escrow, functionName: 'createAgreement', args: [contractor, arbitrator, extraData] }),
    [writeContract],
  )

  // createAgreement's return value is not observable from a transaction, so read it from the event.
  const agreementId = useMemo(() => {
    if (!tx.receipt) return undefined
    const [created] = parseEventLogs({ abi: milestoneEscrowAbi, eventName: 'AgreementCreated', logs: tx.receipt.logs })
    return created?.args.agreementId
  }, [tx.receipt])

  return { ...tx, createAgreement, agreementId }
}

export function useFundMilestone() {
  const tx = useEscrowTransaction()
  const { writeContract } = tx

  const fundMilestone = useCallback(
    (agreementId: bigint, milestoneId: bigint, deadline: bigint, valueWei: bigint) =>
      writeContract({
        ...escrow,
        functionName: 'fundMilestone',
        args: [agreementId, milestoneId, deadline],
        value: valueWei,
      }),
    [writeContract],
  )

  return { ...tx, fundMilestone }
}

export function useSubmitMilestone() {
  const tx = useEscrowTransaction()
  const { writeContract } = tx

  const submitMilestone = useCallback(
    (agreementId: bigint, milestoneId: bigint, ipfsDigest: Hex) =>
      writeContract({ ...escrow, functionName: 'submitMilestone', args: [agreementId, milestoneId, ipfsDigest] }),
    [writeContract],
  )

  return { ...tx, submitMilestone }
}

export function useApproveMilestone() {
  const tx = useEscrowTransaction()
  const { writeContract } = tx

  const approveMilestone = useCallback(
    (agreementId: bigint, milestoneId: bigint) =>
      writeContract({ ...escrow, functionName: 'approveMilestone', args: [agreementId, milestoneId] }),
    [writeContract],
  )

  return { ...tx, approveMilestone }
}

export function useAgreement(agreementId: bigint | undefined) {
  const query = useReadContract({
    ...escrow,
    functionName: 'agreements',
    args: agreementId === undefined ? undefined : [agreementId],
    query: { enabled: agreementId !== undefined },
  })
  const agreement = useMemo(() => {
    if (!query.data) return undefined
    const [client, contractor, arbitrator, arbitratorExtraData, milestoneCount] = query.data
    return { client, contractor, arbitrator, arbitratorExtraData, milestoneCount }
  }, [query.data])
  return { ...query, agreement }
}

export function useMilestone(agreementId: bigint | undefined, milestoneId: bigint | undefined) {
  const enabled = agreementId !== undefined && milestoneId !== undefined
  const query = useReadContract({
    ...escrow,
    functionName: 'getMilestone',
    args: enabled ? [agreementId, milestoneId] : undefined,
    query: { enabled },
  })
  const milestone = useMemo(() => {
    if (!query.data) return undefined
    const [amount, deadline, state, submissionIpfsHash, disputeId] = query.data
    return {
      amount,
      deadline,
      state: MILESTONE_STATES[state] ?? 'Initialized',
      submissionIpfsHash,
      disputeId,
    }
  }, [query.data])
  return { ...query, milestone }
}

export type MilestoneRow =
  | {id: bigint; loaded: false; loading: boolean; error: Error | null}
  | {
    id: bigint
    loaded: true
    amount: bigint
    deadline: bigint
    state: MilestoneStateName
    submissionIpfsHash: Hex
    disputeId: bigint }

export function useMilestones(agreementId: bigint | undefined, milestoneCount: bigint | undefined) {
  const ids = useMemo(
    () => Array.from({length: Number(milestoneCount ?? 0n)}, (_,i) => BigInt(i+1)), [milestoneCount]
  )
  const query = useReadContracts({
    contracts: agreementId === undefined ? [] : ids.map((id) => ({...escrow, functionName: 'getMilestone', args: [agreementId, id]}) as const),
    query: {enabled:agreementId !== undefined && ids.length > 0}
  })

  const milestones = useMemo(
    () => ids.map((id, i): MilestoneRow => {
      const result = query.data?.[i]
      if (!result || result.status !== 'success') return {id, loaded: false, loading: !result, error: result?.error ?? null}
      const [amount, deadline, state, submissionIpfsHash, disputeId] = result.result as readonly [
        bigint, bigint, number, Hex, bigint
      ]
      return {
        id,
        loaded: true,
        amount,
        deadline,
        state: MILESTONE_STATES[state] ?? 'Initialized',
        submissionIpfsHash,
        disputeId
      }
    }), [ids, query.data]
  )
  return {...query, milestones}
}

export function useRaiseDispute() {
  const tx = useEscrowTransaction()
  const { writeContract } = tx
  const raiseDispute = useCallback(
    (agreementId: bigint, milestoneId: bigint, arbitrationFee: bigint) =>
      writeContract({
        ...escrow,
        functionName: 'raiseDispute',
        args: [agreementId, milestoneId],
        value: arbitrationFee,
      }),
    [writeContract],
  )

  const disputeId = useMemo(() => {
    if (!tx.receipt) return undefined
    const [created] = parseEventLogs({ abi: milestoneEscrowAbi, eventName: 'DisputeRaised', logs: tx.receipt.logs })
    return created?.args.disputeId
  }, [tx.receipt])

  return { ...tx, raiseDispute, disputeId }
}

export function useDispute(disputeId: bigint | undefined) {
  const enabled = disputeId !== undefined
  const agreementQuery = useReadContract({
    ...escrow,
    functionName: 'disputeIdToAgreementId',
    args: enabled ? [disputeId] : undefined,
    query: {enabled},
  })
  const milestoneQuery = useReadContract({
    ...escrow,
    functionName: 'disputeIdToMilestoneId',
    args: enabled ? [disputeId] : undefined,
    query: {enabled},
  })
  const agreementId = agreementQuery.data
  const milestoneId = milestoneQuery.data

  return {
    agreementId,
    milestoneId,
    isLoading: enabled && (agreementQuery.isLoading || milestoneQuery.isLoading),
    error: agreementQuery.error ?? milestoneQuery.error,
    isNotFound: agreementId === 0n,
  }
}

export function useAllDisputes(refreshKey = 0) {
  const publicClient = usePublicClient({ chainId: env.chain.id })
  const [disputes, setDisputes] = useState<
    { agreementId: bigint; milestoneId: bigint; disputeId: bigint }[]
  >([])
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)

  useEffect(() => {
    if (!publicClient) {
      setIsLoading(false)
      return
    }

    let cancelled = false

    async function loadDisputes() {
      setIsLoading(true)
      setError(null)

      try {
        const logs = await publicClient.getLogs({
          address: env.escrowAddress,
          fromBlock: 0n, // Fine for local Anvil; see note below for public chains.
          toBlock: 'latest',
        })

        const parsed = parseEventLogs({
          abi: milestoneEscrowAbi,
          eventName: 'DisputeRaised',
          logs,
        })

        if (!cancelled) {
          setDisputes(
            parsed.map(({ args }) => ({
              agreementId: args.agreementId,
              milestoneId: args.milestoneId,
              disputeId: args.disputeId,
            })),
          )
        }
      } catch (cause) {
        if (!cancelled) {
          setError(cause instanceof Error ? cause : new Error(String(cause)))
        }
      } finally {
        if (!cancelled) setIsLoading(false)
      }
    }

    void loadDisputes()

    return () => {
      cancelled = true
    }
  }, [publicClient, refreshKey])

  return { disputes, isLoading, error }
}
