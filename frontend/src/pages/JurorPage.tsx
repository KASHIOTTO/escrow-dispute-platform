import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { formatEther, parseEther, type Address } from "viem";
import { useAccount } from "wagmi";
import { TxStatus } from "../components/TxStatus";
import {
    RULING_LABELS,
    computeCommitHash,
    loadSavedVote,
    newSalt,
    saveVote,
    useCourtActions,
    useJurorCases,
    useJurorStats,
    useVoteStatus,
    type CourtActions,
    type JurorCase,
} from '../hooks/useJurorCourt'

const fmtTime = (t: bigint) => (t > 0n ? new Date(Number(t) * 1000).toLocaleString() : '-')

function StakePanel({ address, actions }: { address: Address; actions: CourtActions }) {
    const {stats} = useJurorStats(address)
    const [amount, setAmount] = useState('100')

    let parsed: bigint | undefined
    try {
        parsed = amount.trim() ? parseEther(amount.trim()) : undefined
    } catch {
        parsed = undefined
    }
    const valid = parsed !== undefined && parsed > 0n
    const busy = actions.isPending || actions.isConfirming
    const needsApproval = valid && (stats?.allowance ?? 0n) < parsed!

    return (
    <section className="panel">
        <h2>Stake</h2>
        {stats && (
        <dl className="details">
            <dt>JURY balance</dt>
            <dd>{formatEther(stats.balance)}</dd>
            <dt>Staked</dt>
            <dd>
            {formatEther(stats.staked)} (minimum {formatEther(stats.minStake)} to be drawn)
            </dd>
            <dt>In juror pool</dt>
            <dd>{stats.inPool ? 'Yes' : 'No'}</dd>
            <dt>Active disputes</dt>
            <dd>{String(stats.activeDisputes)}</dd>
            <dt>ETH rewards</dt>
            <dd>
            {formatEther(stats.ethRewards)} ETH{' '}
            {stats.ethRewards > 0n && (
                <button type="button" className="secondary" disabled={busy} onClick={() => actions.withdrawRewards()}>
                Withdraw
                </button>
            )}
            </dd>
        </dl>
        )}
        <div className="form">
        <label>
            Amount (JURY)
            <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" />
        </label>
        <div className="nav">
            <button
            type="button"
            disabled={!valid || busy}
            onClick={() => (needsApproval ? actions.approve(parsed!) : actions.stake(parsed!))}
            >
            {needsApproval ? 'Approve JURY' : 'Stake'}
            </button>
            <button type="button" className="secondary" disabled={!valid || busy} onClick={() => actions.unstake(parsed!)}>
            Unstake
            </button>
        </div>
        {needsApproval && <p className="muted">Step 1 of 2: approve the court to pull your JURY, then click Stake.</p>}
        </div>
    </section>
    )
}

function CaseCard({ c, address, actions }: { c: JurorCase; address: Address; actions: CourtActions }) {
    const { data: status, error: statusError } = useVoteStatus(c.id, c.round, address)
    const statusUnknown = !status
    const [choice, setChoice] = useState(1)
    const busy = actions.isPending || actions.isConfirming
    const [saved, setSaved] = useState(
        () => loadSavedVote(c.id, c.round, address)
    )
    const [revealSubmitted, setRevealSubmitted] = useState(false)

    const committed = status?.committed ?? false

    const revealedRuling =
        status?.revealedRuling ??
        (saved?.revealed ? BigInt(saved.ruling) : undefined)

    useEffect(() => {
        if (revealSubmitted && actions.isSuccess && saved) {
            const updated = {
                ...saved,
                revealed: true
            }

            saveVote(c.id, c.round, address, updated)
            setSaved(updated)
            setRevealSubmitted(false)
        }
    }, [
        revealSubmitted,
        actions.isSuccess,
        saved,
        c.id,
        c.round,
        address
    ])
 
    async function onCommit() {
        const salt = newSalt()
        const hash = await computeCommitHash(c.id, c.round, address, BigInt(choice), salt)
        actions.commit(c.id, hash, () => saveVote(c.id, c.round, address, { ruling: choice, salt }))
    }

    const choices = Array.from({ length: Number(c.choices) }, (_, i) => i + 1)

    return (
        <section className="panel" data-testid={`case-${c.id}`}>
            <h2>
                Dispute #{String(c.id)} · round {String(c.round + 1n)} <span className={`badge badge--${c.phase.toLowerCase()}`}>{c.phase}</span>
            </h2>
            <dl className="details">
                <dt>Jurors drawn</dt>
                <dd>{String(c.jurorCount)}</dd>
                <dt>Fee pool</dt>
                <dd>{formatEther(c.fee)} ETH</dd>
                <dt>Commit by</dt>
                <dd>{fmtTime(c.commitDeadline)}</dd>
                <dt>Reveal by</dt>
                <dd>{fmtTime(c.revealDeadline)}</dd>
                <dt>Appeal until</dt>
                <dd>{fmtTime(c.appealDeadline)}</dd>
            </dl>

            {statusError && (
                <p className="status status--error">
                    Could not read your vote status from the chain ({statusError.message.split('\n')[0]}). If this is a public RPC, set
                    VITE_COURT_DEPLOY_BLOCK so event lookups do not start at block 0.
                </p>
            )}
            
            {c.phase === 'Commit' &&
                (statusUnknown ? (
                    <p className="muted">Checking whether you have already committed…</p>
                ) : committed ? (
                <>
                    <p className="status status--success">Vote committed. Come back during the reveal phase.</p>
                    {!saved && (
                        <p className="status status--error">
                            Your secret is not saved in this browser, so you will not be able to reveal and will be slashed.
                        </p>
                    )}
                </>
            ) : (
                <div className="form">
                    {choices.map((n) => (
                        <label key={n}>
                            <span>
                                <input type="radio" name={`vote-${c.id}`} checked={choice === n} onChange={() => setChoice(n)} />{' '}
                                {RULING_LABELS[n] ?? `Choice ${n}`}
                            </span>
                        </label>
                    ))}
                    <button type="button" disabled={busy} onClick={() => void onCommit()}>
                        Commit vote
                    </button>
                </div>
            ))}

            {c.phase === 'Reveal' &&
                (revealedRuling !== undefined ? (
                    <p className="status status--success">Revealed: {RULING_LABELS[Number(revealedRuling)] ?? String(revealedRuling)}</p>
                ) : statusUnknown && !saved ? (
                    <p className="muted">Checking your vote status…</p>
                ) : !statusUnknown && !committed ? (
                    <p className="status status--error">You did not commit a vote this round, so you will be slashed.</p>
                ) : saved ? (
                    <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                            actions.reset()
                            setRevealSubmitted(true)
                            actions.reveal(
                                c.id,
                                BigInt(saved.ruling),
                                saved.salt
                            )}}>
                        Reveal vote ({RULING_LABELS[saved.ruling]})
                    </button>
                ) : (
                    <p className="status status--error">Committed, but the secret is missing from this browser. It cannot be revealed.</p>
                ))}

            {c.phase === 'Appeal' && (
                <p className="muted">
                    Voting is over. After the appeal window closes, anyone can execute the ruling and rewards or slashes are applied.
                </p>
            )}
            {c.phase === 'Resolved' && c.closed && (
                <p className="status status--success">Final ruling: {RULING_LABELS[Number(c.finalRuling)] ?? String(c.finalRuling)}</p>
            )}

            {!c.closed && (
                <div className="nav">
                    <button type="button" className="secondary" disabled={busy} onClick={() => actions.advancePhase(c.id)}>
                        Announce phase change
                    </button>
                    {c.phase === 'Appeal' && (
                        <>
                            <button type="button" className="secondary" disabled={busy} onClick={() => actions.slashUnrevealed(c.id)}>
                                Slash non-revealers
                            </button>
                            <button type="button" disabled={busy} onClick={() => actions.executeRuling(c.id)}>
                                Execute ruling
                            </button>
                        </>
                    )}
                </div>
            )}
        </section>
    )
}

export function JurorPage() {
    const { address, isConnected } = useAccount()
    const actions = useCourtActions()
    const queryClient = useQueryClient()
    const { cases, isLoading, error } = useJurorCases(address)

    // After any confirmed transaction, refetch every on-chain read on the page.
    useEffect(() => {
        if (actions.isSuccess) void queryClient.invalidateQueries()
    }, [actions.isSuccess, queryClient])

    if (!isConnected || !address) {
        return (
        <section className="panel">
            <h2>Juror</h2>
            <p className="muted">Connect your wallet to stake and vote.</p>
        </section>
        )
    }

    return (
        <>
            <section className="panel">
                <h2>Juror</h2>
                <p className="muted">Stake JURY, then commit and reveal your vote on the disputes you are drawn for.</p>
                <TxStatus
                    testId="court-tx"
                    hash={actions.hash}
                    isPending={actions.isPending}
                    isConfirming={actions.isConfirming}
                    isSuccess={actions.isSuccess}
                    error={actions.error}
                    successMessage="Transaction confirmed."
                />
            </section>

            <div className="panels">
                <StakePanel address={address} actions={actions} />
            </div>

            <h2>Your cases</h2>
            {isLoading && <p className="muted">Loading cases.</p>}
            {error && <p className="status status--error">Could not load cases: {error.message}</p>}
            {!isLoading && !error && cases.length === 0 && (
                <p className="muted">You have not been drawn for any dispute yet. Stake at least the minimum to enter the pool.</p>
            )}
            <div className="panels">
                {cases.map((c) => (
                    <CaseCard key={String(c.id)} c={c} address={address} actions={actions} />
                ))}
            </div>
        </>
    )
}