import { useCallback, useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import { erc20Abi, toHex, type Address, type Hex } from "viem"
import { readContract } from "wagmi/actions"
import { usePublicClient, useReadContract, useReadContracts, useWaitForTransactionReceipt, useWriteContract } from "wagmi"
import { jurorCourtAbi } from "../abis/JurorCourt"
import { config } from "../config/wagmi"
import { env } from "../config/env"

export const COURT_PHASES = ['Waiting', 'Commit', 'Reveal', 'Appeal', 'Resolved'] as const
export type CourtPhase = (typeof COURT_PHASES)[number]
export const RULING_LABELS: Record<number, string> = {1:'Client wins', 2:'Contractor wins', 3: 'Split 50/50'}

const POLL_MS = 4000
const court = {address: env.courtAddress, abi: jurorCourtAbi, chainId: env.chain.id}
const token = {address: env.juryTokenAddress, abi: erc20Abi, chainId: env.chain.id}

export function useCourtActions() {
    const {writeContract, data: hash, isPending, error: writeError, reset} = useWriteContract()
    const {data: receipt, isLoading: isConfirming, error: receiptError} = useWaitForTransactionReceipt({hash, chainId: env.chain.id})
    const reverted = receipt?.status === 'reverted'

    const approve = useCallback(
        (amount: bigint) => writeContract({ ...token, functionName: 'approve', args: [env.courtAddress, amount] }),
        [writeContract],
    )
    const stake = useCallback(
        (amount: bigint) => writeContract({ ...court, functionName: 'stake', args: [amount] }),
        [writeContract],
    )
    const unstake = useCallback(
        (amount: bigint) => writeContract({ ...court, functionName: 'unstake', args: [amount] }),
        [writeContract],
    )
    const withdrawRewards = useCallback(
        () => writeContract({ ...court, functionName: 'withdrawEthRewards' }),
        [writeContract],
    )
    const commit = useCallback(
        (disputeId: bigint, commitHash: Hex, onSubmitted?: () => void) =>
        writeContract({ ...court, functionName: 'commitVote', args: [disputeId, commitHash] }, { onSuccess: onSubmitted }),
        [writeContract],
    )
    const reveal = useCallback(
        (disputeId: bigint, ruling: bigint, salt: Hex) =>
        writeContract({ ...court, functionName: 'revealVote', args: [disputeId, ruling, salt] }),
        [writeContract],
    )
    const advancePhase = useCallback(
        (disputeId: bigint) => writeContract({ ...court, functionName: 'executePhaseTransition', args: [disputeId] }),
        [writeContract],
    )
    const slashUnrevealed = useCallback(
        (disputeId: bigint) => writeContract({ ...court, functionName: 'slashUnrevealedJurors', args: [disputeId] }),
        [writeContract],
    )
    const executeRuling = useCallback(
        (disputeId: bigint) => writeContract({ ...court, functionName: 'executeRuling', args: [disputeId] }),
        [writeContract],
    )

    return {
        hash,
        reset,
        isPending,
        isConfirming,
        isSuccess: receipt?.status === 'success',
        error: writeError ?? receiptError ?? (reverted ? new Error('Transaction reverted') : null),
        approve,
        stake,
        unstake,
        withdrawRewards,
        commit,
        reveal,
        advancePhase,
        slashUnrevealed,
        executeRuling
    }
}
export type CourtActions = ReturnType<typeof useCourtActions>

export function useJurorStats(juror?: Address) {
    const query = useReadContracts({
        contracts: [
            {...court, functionName: 'stakedBalance', args: [juror!]},
            {...court, functionName: 'activeDisputeCount', args: [juror!]},
            { ...court, functionName: 'ethRewards', args: [juror!] },
            { ...court, functionName: 'inPool', args: [juror!] },
            { ...court, functionName: 'MIN_STAKE' },
            { ...token, functionName: 'balanceOf', args: [juror!] },
            { ...token, functionName: 'allowance', args: [juror!, env.courtAddress] }
        ],
        query: {enabled: !!juror, refetchInterval: POLL_MS}
    })
    const d = query.data
    const stats = d ? 
    {
        staked: d[0].result ?? 0n,
        activeDisputes: d[1].result ?? 0n,
        ethRewards: d[2].result ?? 0n,
        inPool: d[3].result ?? false,
        minStake: d[4].result ?? 0n,
        balance: d[5].result ?? 0n,
        allowance: d[6].result ?? 0n
    } : undefined
    return {...query, stats}
}

export interface JurorCase {
    id: bigint
    round: bigint
    choices: bigint
    closed: boolean
    finalRuling: bigint
    jurorCount: bigint
    fee: bigint
    commitDeadline: bigint
    revealDeadline: bigint
    appealDeadline: bigint
    phase: CourtPhase
}

type DisputeTuple = readonly [Address, bigint, bigint, bigint, boolean]
type RoundTuple = readonly [bigint, bigint, bigint, bigint, bigint, number, bigint, readonly Address[]]

export function useJurorCases(juror?: Address) {
    const countQuery = useReadContract({...court, functionName: 'disputeCount', query: {refetchInterval: POLL_MS}})
    const ids = useMemo(
        () => Array.from({length:Number(countQuery.data ?? 0n)}, (_,i) => BigInt(i+1)),
        [countQuery.data]
    )
    const disputesQuery = useReadContracts({
        contracts: ids.map((id) => ({...court, functionName: 'getDispute', args: [id]}) as const),
        query: {enabled: ids.length > 0, refetchInterval: POLL_MS}
    })
    const roundsQuery = useReadContracts({
        contracts: ids.map((id, i) => {
        const d = disputesQuery.data?.[i]?.result as DisputeTuple | undefined
        return {...court, functionName: 'getRound', args: [id, d?.[2] ?? 0n]} as const}),
        query: {enabled: ids.length > 0 && !!disputesQuery.data, refetchInterval: POLL_MS},
    })

    const cases = useMemo(() => {
        if (!juror) return []
        const out: JurorCase[] = []
        ids.forEach((id, i) => {
            const d = disputesQuery.data?.[i]?.result as DisputeTuple | undefined
            const r = roundsQuery.data?.[i]?.result as RoundTuple | undefined
            if (!d || !r) return
            if (!r[7].some((a) => a.toLowerCase() === juror.toLowerCase())) return
            out.push({
                id,
                round: d[2],
                choices: d[1],
                closed: d[4],
                finalRuling: d[3],
                jurorCount: r[0],
                fee: r[1],
                commitDeadline: r[2],
                revealDeadline: r[3],
                appealDeadline: r[4],
                phase: COURT_PHASES[r[5]] ?? 'Waiting'
            })
        })
        return out.reverse()
    }, [juror, ids, disputesQuery.data, roundsQuery.data])

    return {
        cases,
        isLoading: countQuery.isLoading || disputesQuery.isLoading || roundsQuery.isLoading,
        error: countQuery.error ?? disputesQuery.error ?? roundsQuery.error
    }
}

export function useVoteStatus(disputeId: bigint, round: bigint, juror?: Address) {
    const client = usePublicClient({chainId: env.chain.id})
    return useQuery({
        queryKey: ['court-vote-status', env.courtAddress, disputeId.toString(), round.toString(), juror],
        enabled: !!client && !!juror,
        refetchInterval: POLL_MS,
        retry: 2,
        queryFn: async () => {
            const base = {address: env.courtAddress, abi: jurorCourtAbi, fromBlock: env.courtFromBlock ?? ('earliest' as const)}
            const args = {disputeID: disputeId, roundIndex: round, juror: juror!}
            const [committed, revealed] = await Promise.all([
                client!.getContractEvents({...base, eventName: 'VoteCommitted', args}),
                client!.getContractEvents({...base, eventName: 'VoteRevealed', args})
            ])
            return {committed: committed.length > 0, revealedRuling: revealed[0]?.args.ruling}
        }
    })
}

export interface SavedVote {
    ruling: number
    salt: Hex
    revealed?: boolean
}

const voteKey = (disputeId: bigint, round: bigint, juror: Address) => `court:${env.courtAddress}:${disputeId}:${round}:${juror.toLowerCase()}`

export function loadSavedVote(disputeId: bigint, round: bigint, juror: Address): SavedVote | null {
    try {
        const raw = localStorage.getItem(voteKey(disputeId, round, juror))
        return raw ? (JSON.parse(raw) as SavedVote) : null
    } catch {
        return null
    }
}
export function saveVote(disputeId: bigint, round: bigint, juror: Address, vote: SavedVote) {
    try {
        localStorage.setItem(voteKey(disputeId, round, juror), JSON.stringify(vote))
    } catch {}
}

export const newSalt = (): Hex => toHex(crypto.getRandomValues(new Uint8Array(32)))

export function computeCommitHash(disputeId: bigint, round: bigint, juror: Address, ruling: bigint, salt: Hex) {
    return readContract(config, {...court, functionName: 'hashVote', args: [disputeId, round, juror, ruling, salt]})
}