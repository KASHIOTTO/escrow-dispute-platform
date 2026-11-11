import { useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { formatEther, parseEther, type Address, type Hex } from 'viem'
import { Badge, Countdown, Empty, ErrorNote, Field, FileChip, Money, Spinner, UserLink } from '../components/ui'
import { fileUrl, post, uploadFile, type Json } from '../lib/api'
import { DISPUTE_GAS, appealCost, hashVote, jurorCourtAbi, jurorPosition, juryTokenAbi, milestoneEscrowAbi, pendingWithdrawal, tokenPosition } from '../lib/contracts'
import { RULINGS, dateTime, ethLabel, plural, shortAddress } from '../lib/format'
import { useAction, useApi, useNow } from '../lib/hooks'
import { useSession } from '../lib/session'

const jury = (amount: bigint | string) => `${Number(formatEther(BigInt(amount))).toLocaleString('en-US', { maximumFractionDigits: 2 })} JURY`
const minutes = (seconds: number) => (seconds >= 3600 ? `${Math.round(seconds / 360) / 10} h` : seconds >= 60 ? `${Math.round(seconds / 6) / 10} min` : `${seconds} s`)

export function CourtsPage() {
  const { data: courts, isLoading } = useApi('/courts')
  return (
    <div className="container">
      <h1>Courts and disputes</h1>
      <p className="lede">When a client and a contractor disagree about a delivery, neither Pact nor either side decides. A small jury does: people who staked the JURY token in the court for that kind of work.</p>
      <div className="how-grid">
        <div><span className="step-number">1</span><h3>A dispute is opened</h3><p>Either side pays the arbitration fee. The milestone's funds stay locked and three jurors are drawn at random, weighted by stake.</p></div>
        <div><span className="step-number">2</span><h3>Secret vote, then reveal</h3><p>Jurors read the brief, the delivery and both sides' evidence, and commit a hidden vote. After the deadline they reveal it.</p></div>
        <div><span className="step-number">3</span><h3>Appeal or final</h3><p>Either side can appeal to a jury more than twice the size at double the fee. Otherwise the ruling executes: refund, pay out, or split.</p></div>
      </div>
      <p className="muted">Jurors who vote with the final majority share the fees and the stakes slashed from those who voted against it or did not reveal. That is the incentive to judge carefully.</p>
      <h2>The courts</h2>
      {isLoading && <Spinner />}
      <div className="court-grid">
        {(courts ?? []).map((c: Json) => (
          <div key={c.key} className="card court">
            <h3>{c.name}</h3>
            <p className="muted">{c.description}</p>
            <div className="chips">{c.categories.map((cat: Json) => <Link key={cat.slug} className="chip" to={`/category/${cat.slug}`}>{cat.name}</Link>)}</div>
            {c.parameters ? (
              <dl className="facts">
                <div><dt>Arbitration fee</dt><dd>{ethLabel(c.parameters.arbitration_fee_wei)}</dd></div>
                <div><dt>Jurors staked</dt><dd>{c.parameters.juror_pool_size}</dd></div>
                <div><dt>Vote / reveal / appeal</dt><dd>{minutes(c.parameters.commit_seconds)} / {minutes(c.parameters.reveal_seconds)} / {minutes(c.parameters.appeal_seconds)}</dd></div>
                <div><dt>Disputes</dt><dd>{c.disputes_total} ({c.disputes_open} open)</dd></div>
              </dl>
            ) : <p className="muted small">On-chain parameters are unavailable (is the chain running?).</p>}
            <code className="small" title={c.address}>{shortAddress(c.address)}</code>
          </div>
        ))}
      </div>
      <p><Link className="button" to="/jury">Become a juror</Link></p>
    </div>
  )
}

export function DisputesPage() {
  const { data, isLoading, error } = useApi('/disputes?limit=100')
  return (
    <div className="container">
      <h1>Disputes</h1>
      <p className="muted">Disputes on your orders, and cases you were drawn for as a juror.</p>
      <ErrorNote error={error} />
      {isLoading && <Spinner />}
      <div className="order-list">
        {(data?.items ?? []).map((d: Json) => (
          <Link key={d.id} to={`/disputes/${d.id}`} className="order-row">
            <span className="order-row-main">
              <strong>{d.milestone_title}</strong>
              <span className="muted small">{d.order_title}{d.order_number ? ` · order #${d.order_number}` : ''} · {d.court_name}</span>
              <span className="muted small">You are {d.viewer_role === 'juror' ? 'a juror' : `the ${d.viewer_role}`} · opened {dateTime(d.created_at)}</span>
            </span>
            <span className="order-row-side">
              <Badge state={d.phase} />
              <Money wei={d.amount_wei} />
              {d.phase_ends_at && <span className="muted small">Ends in <Countdown to={d.phase_ends_at} /></span>}
              {d.winning_ruling ? <span className="small">{RULINGS[d.winning_ruling]}</span> : null}
            </span>
          </Link>
        ))}
      </div>
      {data && !data.items.length && <Empty title="No disputes">Good. If a delivery is ever contested, it shows up here. <Link to="/courts">How disputes work</Link></Empty>}
    </div>
  )
}

const voteKey = (court: string, disputeId: number, round: number, juror: string) => `pact.vote.${court}.${disputeId}.${round}.${juror}`.toLowerCase()

function JurorPanel({ dispute, round, act }: { dispute: Json; round: Json; act: ReturnType<typeof useAction> }) {
  const { user } = useSession()
  const me = round.jurors.find((j: Json) => j.juror === user.wallet_address)
  const key = voteKey(dispute.arbitrator_address, dispute.arbitrator_dispute_id, round.round_index, user.wallet_address)
  const stored = (() => { try { return JSON.parse(localStorage.getItem(key) ?? 'null') as { ruling: number; salt: Hex } | null } catch { return null } })()
  const [ruling, setRuling] = useState<number>(stored?.ruling ?? 0)
  const [salt, setSalt] = useState<string>(stored?.salt ?? '')
  if (!me) return null
  const court = dispute.arbitrator_address as Address
  const id = BigInt(dispute.arbitrator_dispute_id)
  const commit = () => act.run('commit', async (send) => {
    if (!ruling) throw new Error('Choose a ruling first')
    const secret = `0x${[...crypto.getRandomValues(new Uint8Array(32))].map((b) => b.toString(16).padStart(2, '0')).join('')}` as Hex
    const commitment = await hashVote(court, dispute.arbitrator_dispute_id, round.round_index, user.wallet_address, ruling, secret)
    localStorage.setItem(key, JSON.stringify({ ruling, salt: secret })) // saved before sending: the reveal needs it
    setSalt(secret)
    await send({ address: court, abi: jurorCourtAbi, functionName: 'commitVote', args: [id, commitment] })
    return 'Vote committed. Come back to reveal it when voting closes.'
  })
  const reveal = () => act.run('reveal', async (send) => {
    if (!ruling || !/^0x[0-9a-fA-F]{64}$/.test(salt)) throw new Error('The ruling and the 32-byte secret from your commit are needed to reveal')
    await send({ address: court, abi: jurorCourtAbi, functionName: 'revealVote', args: [id, BigInt(ruling), salt as Hex] })
    return 'Vote revealed'
  })
  const options = (
    <div className="ruling-options" role="radiogroup" aria-label="Ruling">
      {[1, 2, 3].map((n) => (
        <label key={n} className={ruling === n ? 'active' : ''}><input type="radio" name="ruling" checked={ruling === n} onChange={() => setRuling(n)} /> {RULINGS[n]}</label>
      ))}
    </div>
  )
  return (
    <section className="card juror-panel">
      <h2>Your vote</h2>
      {dispute.phase === 'COMMIT' && !me.committed && <>
        <p>Read the brief, the delivery and the evidence, then choose. Your vote stays hidden until the reveal phase; this browser keeps the secret needed to reveal it.</p>
        {options}
        <div className="actions start"><button className="button" disabled={!!act.busy || !ruling} onClick={commit}>{act.busy === 'commit' ? 'Committing…' : 'Commit vote'}</button></div>
      </>}
      {dispute.phase === 'COMMIT' && me.committed && <p>Your vote is committed{stored ? <> (<strong>{RULINGS[stored.ruling]}</strong>)</> : ''}. Reveal opens in <Countdown to={round.commit_deadline} />. If you do not reveal, part of your stake is slashed.</p>}
      {dispute.phase === 'REVEAL' && me.committed && !me.revealed && <>
        <p>Voting is closed. Reveal your vote before <strong>{dateTime(round.reveal_deadline)}</strong> or lose part of your stake.</p>
        {!stored && <><p className="note">This browser does not have your vote's secret (it was committed elsewhere). Enter the ruling and secret you committed.</p>{options}<Field label="Secret (0x…, 32 bytes)"><input value={salt} onChange={(e) => setSalt(e.target.value.trim())} /></Field></>}
        <div className="actions start"><button className="button" disabled={!!act.busy} onClick={reveal}>{act.busy === 'reveal' ? 'Revealing…' : `Reveal vote${stored ? `: ${RULINGS[stored.ruling]}` : ''}`}</button></div>
      </>}
      {dispute.phase === 'REVEAL' && !me.committed && <p className="muted">You did not commit a vote in this round, so there is nothing to reveal.</p>}
      {me.revealed && <p>You voted: <strong>{RULINGS[me.vote_choice]}</strong>.</p>}
      {['APPEAL', 'EXECUTION', 'RESOLVED'].includes(dispute.phase) && !me.revealed && <p className="muted">You did not reveal a vote in this round.</p>}
      {me.slashed_amount && <p className="danger-text">Slashed: {jury(me.slashed_amount)}.</p>}
    </section>
  )
}

function EvidenceSection({ dispute, act }: { dispute: Json; act: ReturnType<typeof useAction> }) {
  const { site } = useSession()
  const { data: evidence } = useApi(`/disputes/${dispute.id}/evidence`)
  const [title, setTitle] = useState('')
  const [summary, setSummary] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [formKey, setFormKey] = useState(0)
  const party = dispute.viewer_role === 'client' || dispute.viewer_role === 'contractor'
  const submit = (event: FormEvent) => {
    event.preventDefault()
    act.run('evidence', async (send) => {
      if (!file) throw new Error('Attach a file')
      const pinned = await uploadFile(file)
      const saved = await post(`/disputes/${dispute.id}/evidence`, { evidence_title: title, evidence_summary: summary, file_cid: pinned.cid })
      setTitle(''); setSummary(''); setFile(null); setFormKey((k) => k + 1)
      const uri = `/ipfs/${String(saved.erc1497_evidence_url).replace('ipfs://', '')}`
      await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'submitEvidence',
        args: [BigInt(dispute.onchain_agreement_id), BigInt(dispute.milestone_index), uri] })
      return 'Evidence submitted and recorded on-chain'
    })
  }
  return (
    <section>
      <h2>Evidence</h2>
      {(evidence ?? []).map((e: Json) => (
        <div key={e.id} className="deliverable">
          <div className="row between wrap"><strong>{e.title}</strong><span className="muted small">{e.submitter?.name ?? shortAddress(e.submitted_by)} ({e.submitter_role}) · {dateTime(e.submitted_at)}{e.anchored_on_chain ? ' · on-chain' : ''}</span></div>
          <p>{e.description}</p>
          <FileChip cid={e.file_cid} />
        </div>
      ))}
      {evidence && !evidence.length && <p className="muted">No evidence yet.</p>}
      {party && dispute.phase !== 'RESOLVED' && (
        <form className="card stack" onSubmit={submit}>
          <h3>Add evidence</h3>
          <Field label="Title"><input required value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} /></Field>
          <Field label="What does it show?"><textarea required rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
          <Field label="File"><input type="file" required key={formKey} onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
          <div className="actions start"><button className="button" disabled={!!act.busy}>{act.busy === 'evidence' ? 'Submitting…' : 'Submit evidence'}</button></div>
        </form>
      )}
    </section>
  )
}

const PHASES: [string, string][] = [['COMMIT', 'Jurors vote'], ['REVEAL', 'Votes revealed'], ['APPEAL', 'Appeal window'], ['RESOLVED', 'Final ruling']]

export function DisputePage() {
  const { id } = useParams()
  const { data: dispute, isLoading, error } = useApi(`/disputes/${id}`, { refetchInterval: 5_000 })
  const act = useAction()
  const [cost, setCost] = useState<bigint | null>(null)
  const phase = dispute?.phase
  useEffect(() => {
    if (phase === 'APPEAL' && dispute) appealCost(dispute.arbitrator_address, dispute.arbitrator_dispute_id).then(setCost).catch(() => setCost(null))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, dispute?.current_round])
  if (isLoading) return <div className="container"><Spinner /></div>
  if (error || !dispute) return <div className="container narrow"><ErrorNote error={error} /><Empty title="Dispute not available">Only its parties and drawn jurors can open a dispute.</Empty></div>
  const rounds: Json[] = dispute.rounds
  const round = rounds[rounds.length - 1]
  const party = dispute.viewer_role === 'client' || dispute.viewer_role === 'contractor'
  const court = dispute.arbitrator_address as Address
  const stepIndex = PHASES.findIndex(([key]) => key === (phase === 'EXECUTION' ? 'RESOLVED' : phase))
  const tally = round ? [1, 2, 3].map((n) => round.jurors.filter((j: Json) => j.vote_choice === n).reduce((sum: number, j: Json) => sum + j.drawn_votes, 0)) : [0, 0, 0]
  const appeal = () => act.run('appeal', async (send) => {
    await send({ address: court, abi: jurorCourtAbi, functionName: 'appeal', args: [BigInt(dispute.arbitrator_dispute_id), '0x'], value: cost!, gas: DISPUTE_GAS })
    return 'Appeal filed. A larger jury has been drawn.'
  })
  const execute = () => act.run('execute', async (send) => {
    await send({ address: court, abi: jurorCourtAbi, functionName: 'executeRuling', args: [BigInt(dispute.arbitrator_dispute_id)], gas: DISPUTE_GAS })
    return 'Ruling executed'
  })
  return (
    <div className="container">
      <nav className="crumbs"><Link to="/disputes">Disputes</Link><span>›</span><span>Case #{dispute.arbitrator_dispute_id}</span></nav>
      <header className="order-head">
        <div>
          <h1>Dispute: {dispute.milestone_title}</h1>
          <div className="row wrap gap">
            <Badge state={phase} />
            <span className="muted">{dispute.court_name} · round {dispute.current_round + 1}{round ? ` · ${plural(round.drawn_juror_count, 'juror')}` : ''}</span>
            {dispute.order_id && <Link to={`/orders/${dispute.order_id}`}>Order #{dispute.order_number}</Link>}
          </div>
        </div>
        <div className="amount-at-stake"><span className="muted small">At stake</span><Money wei={dispute.amount_wei} /></div>
      </header>
      <ol className="stepper">
        {PHASES.map(([key, label], index) => (
          <li key={key} className={index < stepIndex || phase === 'RESOLVED' ? 'done' : index === stepIndex ? 'current' : ''}>
            <span className="step-number">{index + 1}</span><span>{label}</span>
            {index === stepIndex && dispute.phase_ends_at && <span className="muted small">ends in <Countdown to={dispute.phase_ends_at} /></span>}
          </li>
        ))}
      </ol>
      {phase === 'RESOLVED' && <div className="next-step ok"><strong>Final ruling: {RULINGS[dispute.winning_ruling] ?? 'No ruling'}.</strong> The escrow contract has paid out accordingly.</div>}
      {phase === 'EXECUTION' && <div className="next-step">The appeal window has closed. The ruling is executed automatically within about a minute. <button className="link" disabled={!!act.busy} onClick={execute}>Execute it now</button></div>}
      {phase === 'APPEAL' && (
        <div className="next-step">
          The jury voted. Current result: <strong>{tally.every((t) => t === 0) ? 'no votes revealed (split)' : RULINGS[tally.indexOf(Math.max(...tally)) + 1]}</strong>. It becomes final in <Countdown to={dispute.phase_ends_at} />.
          {party && <> You can appeal to a jury of {round.drawn_juror_count * 2 + 1} for {cost === null ? '…' : ethLabel(cost)}. <button className="button small" disabled={cost === null || !!act.busy} onClick={appeal}>{act.busy === 'appeal' ? 'Appealing…' : 'Appeal'}</button></>}
        </div>
      )}
      <div className="order-layout">
        <div className="order-main">
          {dispute.viewer_role === 'juror' && round && <JurorPanel dispute={dispute} round={round} act={act} />}
          <section>
            <h2>The case</h2>
            <p className="muted">Question for the jury: was this milestone delivered as agreed?</p>
            <div className="card stack">
              <div><h3>Order brief</h3><p className="prose">{dispute.order_requirements || dispute.order_title}</p></div>
              <div><h3>Milestone: {dispute.milestone_title}</h3>{dispute.milestone_description && <p className="prose">{dispute.milestone_description}</p>}</div>
              {dispute.meta_evidence_cid && <a href={fileUrl(dispute.meta_evidence_cid)} target="_blank" rel="noreferrer">Agreed terms as recorded when the order was accepted</a>}
            </div>
            <h3>What was delivered</h3>
            {dispute.deliverables.map((d: Json) => (
              <div key={d.id} className="deliverable">
                <div><strong>{d.title}</strong> <span className="muted small">{dateTime(d.submitted_at)}</span></div>
                {d.description && <p>{d.description}</p>}
                <FileChip cid={d.attachment_cid} name={d.original_filename} size={d.size_bytes} />
              </div>
            ))}
            {!dispute.deliverables.length && <p className="muted">No uploaded deliverable on record.</p>}
          </section>
          <EvidenceSection dispute={dispute} act={act} />
        </div>
        <aside className="order-side">
          <div className="card stack tight">
            <h3>Parties</h3>
            <UserLink user={dispute.client} sub={`Client${dispute.raised_by_role === 'client' ? ' · opened the dispute' : ''}`} />
            <UserLink user={dispute.contractor} sub={`Contractor${dispute.raised_by_role === 'contractor' ? ' · opened the dispute' : ''}`} />
          </div>
          {rounds.slice().reverse().map((r: Json) => (
            <div key={r.round_index} className="card">
              <h3>Round {r.round_index + 1} jury {r.appealed && <span className="muted small">(appealed)</span>}</h3>
              <p className="muted small">Vote by {dateTime(r.commit_deadline)} · reveal by {dateTime(r.reveal_deadline)}</p>
              <ul className="jurors">
                {r.jurors.map((j: Json) => (
                  <li key={j.juror}>
                    <UserLink user={j.user ?? { name: shortAddress(j.juror), wallet_address: j.juror }} size={26} />
                    <span className="small">{j.revealed ? RULINGS[j.vote_choice] : j.committed ? 'Committed' : 'No vote yet'}{j.slashed_amount ? ' · slashed' : ''}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </aside>
      </div>
    </div>
  )
}

function CourtStake({ court, token, act, onChange, version }: { court: Json; token: string; act: ReturnType<typeof useAction>; onChange: () => void; version: number }) {
  const { user } = useSession()
  const [position, setPosition] = useState<{ staked: bigint; rewards: bigint; active: number } | null>(null)
  const [amount, setAmount] = useState('500')
  useEffect(() => { jurorPosition(court.address, user.wallet_address).then(setPosition).catch(() => setPosition(null)) }, [court.address, user.wallet_address, version])
  const parsed = (() => { try { return parseEther(amount as `${number}`) } catch { return 0n } })()
  const stake = () => act.run(`stake-${court.key}`, async (send) => {
    if (parsed <= 0n) throw new Error('Enter an amount of JURY')
    await send({ address: token as Address, abi: juryTokenAbi, functionName: 'approve', args: [court.address, parsed] })
    await send({ address: court.address, abi: jurorCourtAbi, functionName: 'stake', args: [parsed] })
    onChange()
    return `Staked ${jury(parsed)} in the ${court.name}`
  })
  const unstake = () => act.run(`unstake-${court.key}`, async (send) => {
    await send({ address: court.address, abi: jurorCourtAbi, functionName: 'unstake', args: [parsed] })
    onChange()
    return `Unstaked ${jury(parsed)}`
  })
  const withdraw = () => act.run(`rewards-${court.key}`, async (send) => {
    await send({ address: court.address, abi: jurorCourtAbi, functionName: 'withdrawEthRewards', args: [] })
    onChange()
    return 'Juror fees withdrawn to your wallet'
  })
  const minStake = court.parameters ? BigInt(court.parameters.min_stake) : 0n
  return (
    <div className="card court" data-court={court.key}>
      <h3>{court.name}</h3>
      <p className="muted small">{court.categories.map((c: Json) => c.name).join(' · ')}</p>
      <dl className="facts">
        <div><dt>Your stake</dt><dd>{position ? jury(position.staked) : '…'}</dd></div>
        <div><dt>Status</dt><dd>{position && position.staked >= minStake && minStake > 0n ? 'In the juror pool' : `Not eligible (min ${jury(minStake)})`}</dd></div>
        <div><dt>Open cases</dt><dd>{position?.active ?? '…'}</dd></div>
        <div><dt>Fees earned</dt><dd>{position ? ethLabel(position.rewards) : '…'}</dd></div>
      </dl>
      <div className="row gap wrap">
        <label className="inline-field"><input aria-label={`Amount of JURY for ${court.name}`} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /><span>JURY</span></label>
        <button className="button small" disabled={!!act.busy} onClick={stake}>Stake</button>
        <button className="button ghost small" disabled={!!act.busy || !position || position.staked === 0n} onClick={unstake}>Unstake</button>
        {position && position.rewards > 0n && <button className="button ghost small" disabled={!!act.busy} onClick={withdraw}>Withdraw fees</button>}
      </div>
    </div>
  )
}

export function JuryPage() {
  const { user, site } = useSession()
  const act = useAction()
  const now = useNow(30_000)
  const { data: courts } = useApi('/courts')
  const { data: board } = useApi(`/juror/${user.wallet_address}/disputes`, { refetchInterval: 10_000 })
  const [token, setToken] = useState<{ balance: bigint; faucetClaimed: boolean } | null>(null)
  const [pending, setPending] = useState<bigint>(0n)
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (!site?.jury_token_address) return
    tokenPosition(site.jury_token_address, user.wallet_address).then(setToken).catch(() => setToken(null))
    pendingWithdrawal(site.escrow_address, user.wallet_address).then(setPending).catch(() => undefined)
  }, [site, user.wallet_address, version, now])
  const bump = () => setVersion((v) => v + 1)
  const faucet = () => act.run('faucet', async (send) => {
    await send({ address: site.jury_token_address, abi: juryTokenAbi, functionName: 'faucet', args: [] })
    bump()
    return 'You received 1,000 JURY'
  })
  return (
    <div className="container">
      <h1>Jury duty</h1>
      <p className="lede">Stake JURY in the courts you know something about. Staked jurors are drawn at random for disputes there, earn the arbitration fees when they vote with the majority, and lose part of their stake when they do not vote or vote against it.</p>
      <div className="card row between wrap gap">
        <div><span className="muted small">Wallet balance</span><div className="big">{token ? jury(token.balance) : '…'}</div></div>
        {token && !token.faucetClaimed && <button className="button" disabled={!!act.busy} onClick={faucet}>{act.busy === 'faucet' ? 'Claiming…' : 'Get 1,000 test JURY'}</button>}
        {token?.faucetClaimed && <span className="muted small">Test-token faucet already claimed for this wallet.</span>}
        {pending > 0n && <button className="button ghost" disabled={!!act.busy} onClick={() => act.run('pending', async (send) => { await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'withdrawPending', args: [] }); bump(); return 'Withdrawn' })}>Withdraw {ethLabel(pending)} held by the escrow</button>}
      </div>
      <h2>Cases waiting for you</h2>
      <div className="order-list">
        {(board?.active_drawn_disputes ?? []).map((d: Json) => (
          <Link key={d.dispute_uuid} to={`/disputes/${d.dispute_uuid}`} className="order-row">
            <span className="order-row-main"><strong>{d.order_title}</strong><span className="muted small">{d.court_name} · case #{d.dispute_id} · round {d.round_index + 1}</span></span>
            <span className="order-row-side">
              <Badge state={d.phase} />
              <span className="small">{d.phase === 'COMMIT' ? (d.has_committed ? 'Vote committed' : 'Vote needed') : d.phase === 'REVEAL' ? (d.has_revealed ? 'Revealed' : d.has_committed ? 'Reveal needed' : 'Missed the vote') : ''}</span>
              {d.phase_ends_at && <span className="muted small">Ends in <Countdown to={d.phase_ends_at} /></span>}
            </span>
          </Link>
        ))}
      </div>
      {board && !board.active_drawn_disputes.length && <p className="muted">No open cases. You are notified when you are drawn.</p>}
      <h2>Your courts</h2>
      <div className="court-grid">
        {(courts ?? []).map((c: Json) => <CourtStake key={c.key} court={c} token={site?.jury_token_address} act={act} onChange={bump} version={version} />)}
      </div>
      {board?.past_disputes.length > 0 && <>
        <h2>Past cases</h2>
        <div className="order-list">
          {board.past_disputes.map((d: Json) => (
            <Link key={`${d.dispute_uuid}-${d.round_index}`} to={`/disputes/${d.dispute_uuid}`} className="order-row">
              <span className="order-row-main"><strong>{d.order_title}</strong><span className="muted small">{d.court_name} · round {d.round_index + 1}</span></span>
              <span className="order-row-side"><span className="small">{d.vote_choice ? `You voted: ${RULINGS[d.vote_choice]}` : 'No vote revealed'}</span>{d.winning_ruling ? <span className="muted small">Final: {RULINGS[d.winning_ruling]}</span> : null}{d.slashed_amount && <span className="small danger-text">Slashed {jury(d.slashed_amount)}</span>}</span>
            </Link>
          ))}
        </div>
      </>}
    </div>
  )
}
