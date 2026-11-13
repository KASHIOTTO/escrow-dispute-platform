import { useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import type { Address } from 'viem'
import { MilestoneRows, emptyMilestone, milestonePayload, type MilestoneDraft } from '../components/MilestoneRows'
import { Badge, Countdown, Empty, ErrorNote, Field, FileChip, Modal, Money, Spinner, StarPicker, Stars, Tabs, UserLink } from '../components/ui'
import { api, fileUrl, post, type Json } from '../lib/api'
import { arbitrationCost, cidToBytes32, milestoneEscrowAbi } from '../lib/contracts'
import { dateTime, ethLabel, plural, shortAddress, stateLabel } from '../lib/format'
import { useAction, useApi } from '../lib/hooks'
import { useSession } from '../lib/session'
import { Thread } from './Inbox'

const LIST_TABS: [string, string][] = [['open', 'Open'], ['pending', 'Awaiting action'], ['active', 'In progress'], ['completed', 'Completed'], ['closed', 'Cancelled'], ['all', 'All']]

export function OrdersPage() {
  const [params, setParams] = useSearchParams()
  const state = params.get('state') ?? 'open'
  const role = params.get('role') ?? 'any'
  const { data, isLoading, error } = useApi(`/orders?state=${state}&role=${role}&limit=100`)
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    next.set(key, value)
    setParams(next, { replace: true })
  }
  return (
    <div className="container">
      <div className="section-head">
        <h1>Orders</h1>
        <div className="segmented" role="group" aria-label="Role">
          {[['any', 'All'], ['client', 'Buying'], ['contractor', 'Selling']].map(([value, label]) => (
            <button key={value} className={role === value ? 'active' : ''} aria-pressed={role === value} onClick={() => set('role', value)}>{label}</button>
          ))}
        </div>
      </div>
      <Tabs tabs={LIST_TABS.map(([key, label]) => [key, label])} value={state} onChange={(value) => set('state', value)} />
      <ErrorNote error={error} />
      {isLoading ? <Spinner /> : (
        <div className="order-list">
          {(data?.items ?? []).map((order: Json) => {
            const other = order.role === 'client' ? order.contractor : order.client
            return (
              <Link key={order.id} to={`/orders/${order.id}`} className="order-row">
                <span className="order-thumb">{order.service?.cover_cid ? <img src={fileUrl(order.service.cover_cid)} alt="" /> : <span>#{order.order_number}</span>}</span>
                <span className="order-row-main">
                  <strong>{order.title}</strong>
                  <span className="muted small">#{order.order_number} · {order.role === 'client' ? 'Contractor' : 'Client'}: {other.name}</span>
                  <span className="progress" aria-label={`${order.milestones_done} of ${order.milestone_count} milestones done`}>
                    {order.milestone_states.map((s: string, i: number) => <span key={i} className={`progress-step s-${s}`} title={stateLabel(s)} />)}
                    <span className="muted small">{order.milestones_done}/{order.milestone_count} milestones</span>
                  </span>
                </span>
                <span className="order-row-side">
                  <Badge state={order.effective_status} />
                  <Money wei={order.totals.total_wei} />
                  {order.next_deadline && <span className="muted small">Due in <Countdown to={order.next_deadline} done="moments" /></span>}
                  {order.awaiting_funding && order.role === 'client' && <span className="small accent">Fund to continue</span>}
                  {order.unread > 0 && <span className="pill hot">{order.unread} new</span>}
                </span>
              </Link>
            )
          })}
        </div>
      )}
      {data && !data.items.length && <Empty title="Nothing here">{state === 'open' ? <>Find a service on the <Link to="/search">marketplace</Link>, or wait for a client to order one of <Link to="/selling">your listings</Link>.</> : 'No orders in this view.'}</Empty>}
    </div>
  )
}

const toLocalInput = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)

function FundModal({ order, item, onClose, act }: { order: Json; item: Json; onClose: () => void; act: ReturnType<typeof useAction> }) {
  const { site } = useSession()
  const [deadline, setDeadline] = useState(toLocalInput(new Date(Date.now() + item.delivery_days * 86_400_000)))
  const fund = () => act.run('fund', async (send) => {
    const due = Math.floor(new Date(deadline).getTime() / 1000)
    if (!due || due <= Date.now() / 1000 + 60) throw new Error('Pick a deadline at least a few minutes from now')
    const value = BigInt(item.amount_wei)
    if (!order.agreement) {
      await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'openOrder', value,
        args: [order.contractor.wallet_address as Address, order.arbitrator_address as Address, '0x', order.order_ref, order.meta_evidence_uri ?? '', BigInt(due)] })
    } else {
      await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'fundMilestone', value,
        args: [BigInt(order.agreement.onchain_agreement_id), BigInt(item.position), BigInt(due)] })
    }
    onClose()
    return `${ethLabel(item.amount_wei)} is now in escrow for “${item.title}”`
  })
  return (
    <Modal title="Fund this milestone" onClose={onClose}>
      <div className="stack">
        <div className="summary-line"><strong>{item.title}</strong><Money wei={item.amount_wei} /></div>
        <Field label="Delivery deadline" hint={`Agreed delivery time: ${plural(item.delivery_days, 'day')} after funding. If nothing is delivered by the deadline, the funds return to you automatically.`}>
          <input type="datetime-local" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
        </Field>
        <p className="note">Your wallet sends {ethLabel(item.amount_wei)} to the escrow contract. It is released to {order.contractor.name} when you approve the delivery, or automatically {Math.round(order.review_period_seconds / 3600)} hours after delivery if you neither approve nor dispute.</p>
        <div className="actions"><button className="button ghost" onClick={onClose}>Cancel</button><button className="button" disabled={!!act.busy} onClick={fund}>{act.busy ? 'Confirming…' : `Fund ${ethLabel(item.amount_wei)}`}</button></div>
      </div>
    </Modal>
  )
}

function DeliverModal({ order, item, onClose, act }: { order: Json; item: Json; onClose: () => void; act: ReturnType<typeof useAction> }) {
  const { site } = useSession()
  const [title, setTitle] = useState(item.state === 'SUBMITTED' ? 'Revised delivery' : 'Delivery')
  const [description, setDescription] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const deliver = (event: FormEvent) => {
    event.preventDefault()
    act.run('deliver', async (send) => {
      if (!file) throw new Error('Attach the file you are delivering')
      const form = new FormData()
      form.append('submission_title', title)
      form.append('deliverable_description', description)
      form.append('file', file)
      const uploaded = await api(`/agreements/${order.agreement.id}/milestones/${item.onchain.milestone_id}/submit`, { form })
      const cid = String(uploaded.ipfs_metadata_url).replace('ipfs://', '')
      await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'submitMilestone',
        args: [BigInt(order.agreement.onchain_agreement_id), BigInt(item.position), cidToBytes32(cid)] })
      onClose()
      return 'Delivered. The client has been notified.'
    })
  }
  return (
    <Modal title={item.state === 'SUBMITTED' ? 'Deliver a revision' : 'Deliver your work'} onClose={onClose}>
      <form className="stack" onSubmit={deliver}>
        <Field label="Title"><input required value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} /></Field>
        <Field label="Message to the client"><textarea required rows={4} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What is included, and anything the client should check" /></Field>
        <Field label="File" hint="Stored on IPFS; its fingerprint is recorded on-chain as proof of what was delivered and when."><input type="file" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
        <div className="actions"><button type="button" className="button ghost" onClick={onClose}>Cancel</button><button className="button" disabled={!!act.busy}>{act.busy ? 'Delivering…' : 'Deliver'}</button></div>
      </form>
    </Modal>
  )
}

function DisputeModal({ order, item, onClose, act }: { order: Json; item: Json; onClose: () => void; act: ReturnType<typeof useAction> }) {
  const { site } = useSession()
  const [fee, setFee] = useState<bigint | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  if (fee === null && !failed) arbitrationCost(order.arbitrator_address).then(setFee).catch((e) => setFailed(String(e.shortMessage ?? e.message ?? e)))
  const raise = () => act.run('dispute', async (send) => {
    await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName: 'raiseDispute', value: fee!, padGas: true,
      args: [BigInt(order.agreement.onchain_agreement_id), BigInt(item.position)] })
    onClose()
    return 'Dispute opened. A jury has been drawn; add your evidence on the dispute page.'
  })
  return (
    <Modal title="Open a dispute" onClose={onClose}>
      <div className="stack">
        <p>The <strong>{order.court?.name ?? 'court'}</strong> will decide what happens to <Money wei={item.onchain.amount_wei} /> for “{item.title}”. Three jurors are drawn at random from people who staked in this court. They vote in secret, and either side can appeal to a larger jury.</p>
        <ul className="ticks">
          <li>Possible rulings: refund the client, pay the contractor, or split the payment.</li>
          <li>Both sides can upload evidence while jurors vote.</li>
          <li>You pay the arbitration fee now: {fee === null ? 'reading…' : <strong>{ethLabel(fee)}</strong>}. It pays the jurors and is not returned.</li>
        </ul>
        {failed && <div className="note note-error">Could not read the court's fee: {failed}</div>}
        <div className="actions"><button className="button ghost" onClick={onClose}>Not now</button><button className="button danger" disabled={fee === null || !!act.busy} onClick={raise}>{act.busy ? 'Opening…' : 'Open dispute'}</button></div>
      </div>
    </Modal>
  )
}

function MilestoneCard({ order, item, number, act }: { order: Json; item: Json; number: number; act: ReturnType<typeof useAction> }) {
  const { site } = useSession()
  const [modal, setModal] = useState<'fund' | 'deliver' | 'dispute' | 'revision' | 'extend' | null>(null)
  const [text, setText] = useState('')
  const chain = item.onchain
  const role = order.role
  const party = role === 'client' || role === 'contractor'
  const mine = item.proposed_by?.toLowerCase() === (role === 'client' ? order.client : order.contractor).wallet_address.toLowerCase()
  const open = ['ACCEPTED', 'ACTIVE', 'COMPLETED'].includes(order.status)
  const ids = chain ? [BigInt(order.agreement.onchain_agreement_id), BigInt(item.position)] as const : null
  const overdue = chain?.deadline && Date.parse(chain.deadline) < Date.now()
  const escrowCall = (name: string, functionName: string, message: string, extra: readonly unknown[] = []) =>
    act.run(name, async (send) => {
      await send({ address: site.escrow_address, abi: milestoneEscrowAbi, functionName, args: [...ids!, ...extra] })
      return message
    })
  const offchain = (action: string, message: string) => act.run(action, async () => {
    await post(`/orders/${order.id}/milestones/${item.id}/${action}`)
    return message
  })
  return (
    <article className={`milestone state-${item.state}`} data-position={item.position}>
      <header>
        <span className="step-number">{number}</span>
        <div className="milestone-title"><h3>{item.title}</h3>{item.description && <p className="muted">{item.description}</p>}</div>
        <div className="milestone-side"><Money wei={chain?.amount_wei ?? item.amount_wei} /><Badge state={item.state} /></div>
      </header>
      <div className="milestone-meta">
        {!chain && <span>{plural(item.delivery_days, 'day')} delivery after funding</span>}
        {(chain && item.state) === 'DEPOSITED' && <span>{overdue ? 'Deadline passed' : <>Due in <Countdown to={chain.deadline} /></>} ({dateTime(chain.deadline)})</span>}
        {(chain && item.state) === 'SUBMITTED' && <span>Delivered {dateTime(chain.submitted_at)}. Released automatically in <Countdown to={chain.settle_at} done="a moment" /> unless the client approves or disputes.</span>}
        {chain?.dispute && <Link to={`/disputes/${chain.dispute.id}`} className="accent">View the dispute →</Link>}
      </div>
      {chain?.deliverables.length > 0 && (
        <div className="deliverables">
          {chain.deliverables.map((d: Json) => (
            <div key={d.id} className="deliverable">
              <div><strong>{d.title}</strong> <span className="muted small">{dateTime(d.submitted_at)}{d.anchored_on_chain ? ' · recorded on-chain' : ' · upload only (not on-chain)'}</span></div>
              {d.description && <p>{d.description}</p>}
              <FileChip cid={d.attachment_cid} name={d.original_filename} size={d.size_bytes} />
            </div>
          ))}
        </div>
      )}
      {party && (
        <div className="milestone-actions">
          {item.status === 'PROPOSED' && !mine && <>
            <button className="button small" disabled={!!act.busy} onClick={() => offchain('accept', 'Milestone agreed')}>Agree</button>
            <button className="button ghost small" disabled={!!act.busy} onClick={() => offchain('decline', 'Milestone declined')}>Decline</button>
          </>}
          {item.status === 'PROPOSED' && mine && <><span className="muted small">Waiting for the other side to agree.</span><button className="button ghost small" disabled={!!act.busy} onClick={() => offchain('withdraw', 'Proposal withdrawn')}>Withdraw</button></>}
          {item.state === 'AGREED' && open && role === 'client' && (order.agreement || item.position === 1
            ? <button className="button small" onClick={() => setModal('fund')}>Fund milestone</button>
            : <span className="muted small">Fund the first milestone to start this order.</span>)}
          {item.state === 'AGREED' && open && role === 'contractor' && <span className="muted small">Waiting for the client to fund this milestone.</span>}
          {item.state === 'AGREED' && open && item.position !== 1 && <button className="button ghost small" disabled={!!act.busy} onClick={() => offchain('withdraw', 'Milestone removed')}>Remove</button>}
          {(chain && item.state) === 'DEPOSITED' && role === 'contractor' && <button className="button small" onClick={() => setModal('deliver')}>Deliver work</button>}
          {(chain && item.state) === 'DEPOSITED' && role === 'client' && <button className="button ghost small" onClick={() => { setText(toLocalInput(new Date(Date.parse(chain.deadline) + 86_400_000))); setModal('extend') }}>Extend deadline</button>}
          {(chain && item.state) === 'DEPOSITED' && role === 'client' && overdue && <button className="button small" disabled={!!act.busy} onClick={() => escrowCall('refund', 'refundMilestone', 'Funds returned to your wallet')}>Reclaim funds</button>}
          {(chain && item.state) === 'SUBMITTED' && role === 'client' && <>
            <button className="button small" disabled={!!act.busy} onClick={() => escrowCall('approve', 'approveMilestone', 'Approved. Payment released to the contractor.')}>Approve and release payment</button>
            <button className="button ghost small" onClick={() => { setText(''); setModal('revision') }}>Request a revision</button>
          </>}
          {(chain && item.state) === 'SUBMITTED' && role === 'contractor' && <button className="button ghost small" onClick={() => setModal('deliver')}>Deliver a revision</button>}
          {(chain && item.state) === 'SUBMITTED' && <button className="button ghost small danger-text" onClick={() => setModal('dispute')}>Open a dispute</button>}
          {['DEPOSITED', 'SUBMITTED'].includes(chain ? item.state : "") && role === 'contractor' && <button className="button ghost small" disabled={!!act.busy} onClick={() => window.confirm(`Return ${ethLabel(chain.amount_wei)} to the client and cancel this milestone?`) && escrowCall('refund', 'refundMilestone', 'Milestone refunded to the client')}>Refund the client</button>}
        </div>
      )}
      {modal === 'fund' && <FundModal order={order} item={item} act={act} onClose={() => setModal(null)} />}
      {modal === 'deliver' && <DeliverModal order={order} item={item} act={act} onClose={() => setModal(null)} />}
      {modal === 'dispute' && <DisputeModal order={order} item={item} act={act} onClose={() => setModal(null)} />}
      {modal === 'revision' && (
        <Modal title="Request a revision" onClose={() => setModal(null)}>
          <form className="stack" onSubmit={(event) => { event.preventDefault(); act.run('revision', async () => { await post(`/orders/${order.id}/revision`, { milestone_position: item.position, message: text }); setModal(null); setText(''); return 'Revision requested' }) }}>
            <Field label="What should change?" hint="The contractor can deliver again. The review period restarts with the new delivery."><textarea required rows={4} value={text} onChange={(e) => setText(e.target.value)} /></Field>
            <div className="actions"><button type="button" className="button ghost" onClick={() => setModal(null)}>Cancel</button><button className="button" disabled={!!act.busy}>Send</button></div>
          </form>
        </Modal>
      )}
      {modal === 'extend' && (
        <Modal title="Extend the deadline" onClose={() => setModal(null)}>
          <form className="stack" onSubmit={(event) => { event.preventDefault(); const due = Math.floor(new Date(text).getTime() / 1000); if (!due) return; escrowCall('extend', 'extendDeadline', 'Deadline extended', [BigInt(due)]).then((ok) => ok && setModal(null)) }}>
            <Field label="New deadline" hint="Must be later than the current one."><input type="datetime-local" required value={text} onChange={(e) => setText(e.target.value)} /></Field>
            <div className="actions"><button type="button" className="button ghost" onClick={() => setModal(null)}>Cancel</button><button className="button" disabled={!!act.busy}>Extend</button></div>
          </form>
        </Modal>
      )}
    </article>
  )
}

const EVENT_LABELS: Record<string, string> = {
  requested: 'Order requested', offered: 'Custom offer sent', accepted: 'Terms accepted', declined: 'Declined', cancelled: 'Cancelled',
  completed: 'Order completed', reviewed: 'Review left', revision_requested: 'Revision requested', milestone_proposed: 'Milestone proposed',
  milestone_agreed: 'Milestone agreed', milestone_declined: 'Milestone declined', milestone_withdrawn: 'Milestone withdrawn',
  AgreementCreated: 'Escrow agreement created on-chain', AgreementReference: 'Agreement linked to this order', MilestoneFunded: 'Milestone funded',
  MilestoneDeadlineExtended: 'Deadline extended', MilestoneSubmitted: 'Work delivered', MilestoneApproved: 'Payment released',
  MilestoneRefunded: 'Milestone refunded', DisputeRaised: 'Dispute opened', RulingExecuted: 'Jury ruling executed', Evidence: 'Evidence recorded on-chain',
}

function nextStep(order: Json): string {
  const client = order.role === 'client'
  const initiator = (order.initiated_by === 'client') === client
  if (order.status === 'REQUESTED' || order.status === 'OFFERED') return initiator ? `Waiting for ${client ? order.contractor.name : order.client.name} to answer.` : 'Review the terms below, then accept or decline.'
  if (order.status === 'ACCEPTED') return client ? 'Terms are agreed. Fund the first milestone to start the work.' : 'Terms are agreed. Work starts when the client funds the first milestone.'
  if (order.effective_status === 'IN_DISPUTE') return 'A milestone is in dispute. Follow it on the dispute page and add your evidence.'
  if (order.status === 'ACTIVE') {
    const states: string[] = order.milestones.map((m: Json) => m.state)
    if (states.includes('SUBMITTED')) return client ? 'A delivery is waiting for your review.' : 'Delivered. Waiting for the client to review.'
    if (states.includes('DEPOSITED')) return client ? 'The contractor is working on the funded milestone.' : 'A milestone is funded. Deliver before the deadline.'
    if (states.includes('PROPOSED')) return 'A proposed milestone is waiting for an answer.'
    if (states.includes('AGREED')) return client ? 'Fund the next milestone to continue.' : 'Waiting for the client to fund the next milestone.'
  }
  if (order.status === 'COMPLETED') return order.can_review ? 'All done. Leave a review for the other side.' : 'This order is complete. You can still add a follow-up milestone.'
  return order.close_reason ?? 'This order is closed.'
}

export function OrderPage() {
  const { id } = useParams()
  const { data: order, isLoading, error } = useApi(`/orders/${id}`, { refetchInterval: 20_000, background: true })
  const act = useAction()
  const [adding, setAdding] = useState(false)
  const [rows, setRows] = useState<MilestoneDraft[]>([emptyMilestone()])
  const [reason, setReason] = useState('')
  const [rating, setRating] = useState(5)
  const [comment, setComment] = useState('')
  if (isLoading) return <div className="container"><Spinner /></div>
  if (error || !order) return <div className="container narrow"><ErrorNote error={error} /><Empty title="Order not available">Only the client, the contractor and jurors of its disputes can open an order.</Empty></div>
  const party = order.role === 'client' || order.role === 'contractor'
  const other = order.role === 'client' ? order.contractor : order.client
  const negotiating = order.status === 'REQUESTED' || order.status === 'OFFERED'
  const initiator = (order.initiated_by === 'client') === (order.role === 'client')
  const visible = order.milestones.filter((m: Json) => !['DECLINED', 'WITHDRAWN'].includes(m.status))
  const simple = (path: string, body: object, message: string) => act.run(path, async () => { await post(`/orders/${order.id}/${path}`, body); return message })
  const propose = (event: FormEvent) => {
    event.preventDefault()
    act.run('propose', async () => {
      const parsed = milestonePayload(rows)
      if (parsed.error) throw new Error(parsed.error)
      await post(`/orders/${order.id}/milestones`, parsed.items![0])
      setAdding(false)
      setRows([emptyMilestone()])
      return 'Milestone proposed. The other side has been asked to agree.'
    })
  }
  return (
    <div className="container">
      <nav className="crumbs"><Link to="/orders">Orders</Link><span>›</span><span>#{order.order_number}</span></nav>
      <div className="order-layout">
        <div className="order-main">
          <header className="order-head">
            <div><h1>{order.title}</h1>
              <div className="row wrap gap"><Badge state={order.effective_status} /><span className="muted">Order #{order.order_number}</span>{order.package_tier && <span className="muted">{order.package_tier} package</span>}{order.service && <Link to={`/services/${order.service.id}`}>View listing</Link>}</div>
            </div>
          </header>
          {party && <div className="next-step" role="status"><strong>Next:</strong> {nextStep(order)}</div>}
          {order.role === 'juror' && <div className="next-step">You are viewing this order as a juror of one of its disputes.</div>}
          {party && negotiating && (
            <div className="card stack">
              {initiator ? <button className="button ghost" disabled={!!act.busy} onClick={() => simple('cancel', { reason }, 'Withdrawn')}>Withdraw this {order.status === 'OFFERED' ? 'offer' : 'request'}</button> : (
                <>
                  <Field label="Message (optional, shown if you decline)"><input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} /></Field>
                  <div className="actions start"><button className="button" disabled={!!act.busy} onClick={() => simple('accept', {}, 'Accepted')}>{order.status === 'OFFERED' ? 'Accept offer' : 'Accept order'}</button><button className="button ghost" disabled={!!act.busy} onClick={() => simple('decline', { reason }, 'Declined')}>Decline</button></div>
                </>
              )}
            </div>
          )}
          <section>
            <h2>Brief</h2>
            <p className="prose">{order.requirements || 'No written brief.'}</p>
          </section>
          <section>
            <div className="section-head"><h2>Milestones</h2>{party && ['ACCEPTED', 'ACTIVE', 'COMPLETED'].includes(order.status) && !adding && <button className="button ghost small" onClick={() => setAdding(true)}>Add a milestone</button>}</div>
            {visible.map((item: Json, index: number) => <MilestoneCard key={item.id} order={order} item={item} number={index + 1} act={act} />)}
            {adding && (
              <form className="card stack" onSubmit={propose}>
                <h3>Propose a milestone</h3>
                <p className="muted">It joins this agreement once {other.name} agrees. The client then funds it like the others.</p>
                <MilestoneRows rows={rows} onChange={setRows} single />
                <div className="actions"><button type="button" className="button ghost" onClick={() => setAdding(false)}>Cancel</button><button className="button" disabled={!!act.busy}>Propose</button></div>
              </form>
            )}
            {order.status === 'ACCEPTED' && party && <button className="link" disabled={!!act.busy} onClick={() => window.confirm('Cancel this order? Nothing has been funded yet.') && simple('cancel', { reason: '' }, 'Order cancelled')}>Cancel this order</button>}
          </section>
          {(order.can_review || order.reviews.length > 0) && (
            <section>
              <h2>Reviews</h2>
              {order.reviews.map((r: Json) => <div key={r.id} className="review"><UserLink user={r.reviewer} size={30} sub={r.reviewer_role === 'client' ? 'Client' : 'Contractor'} /><Stars rating={r.rating} />{r.comment && <p>{r.comment}</p>}</div>)}
              {order.can_review && (
                <form className="card stack" onSubmit={(event) => { event.preventDefault(); simple('reviews', { rating, comment }, 'Thanks for the review') }}>
                  <h3>How was working with {other.name}?</h3>
                  <StarPicker value={rating} onChange={setRating} />
                  <textarea rows={3} placeholder="Share details (optional)" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={3000} />
                  <div className="actions start"><button className="button" disabled={!!act.busy}>Submit review</button></div>
                </form>
              )}
            </section>
          )}
          <section>
            <h2>Activity</h2>
            <ol className="timeline">
              {order.timeline.map((e: Json, i: number) => (
                <li key={i} className={e.source}>
                  <span className="timeline-dot" />
                  <div><strong>{EVENT_LABELS[e.event] ?? e.event}</strong>{e.milestone_position ? <span className="muted"> · milestone {visible.findIndex((m: Json) => m.position === e.milestone_position) + 1 || e.milestone_position}</span> : null}
                    <div className="muted small">{dateTime(e.at)}{e.tx_hash && <> · tx <code title={e.tx_hash}>{shortAddress(e.tx_hash)}</code></>}{e.data?.reason ? ` · “${e.data.reason}”` : ''}</div></div>
                </li>
              ))}
            </ol>
          </section>
        </div>
        <aside className="order-side">
          <div className="card">
            <h3>Summary</h3>
            <dl className="facts wide">
              <div><dt>Agreed total</dt><dd><Money wei={order.totals.total_wei} /></dd></div>
              <div><dt>In escrow</dt><dd><Money wei={order.totals.in_escrow_wei} /></dd></div>
              <div><dt>Released</dt><dd><Money wei={order.totals.released_wei} /></dd></div>
              {order.totals.refunded_wei !== '0' && <div><dt>Refunded</dt><dd><Money wei={order.totals.refunded_wei} /></dd></div>}
              {order.totals.ruled_wei !== '0' && <div><dt>Decided by jury</dt><dd><Money wei={order.totals.ruled_wei} /></dd></div>}
            </dl>
            <div className="stack tight">
              <UserLink user={order.client} sub="Client" />
              <UserLink user={order.contractor} sub="Contractor" />
            </div>
            <p className="small muted">Disputes: <Link to="/courts">{order.court?.name ?? 'No court'}</Link>
              {order.agreement && <><br />On-chain agreement #{order.agreement.onchain_agreement_id}</>}
              {order.meta_evidence_cid && <><br /><a href={fileUrl(order.meta_evidence_cid)} target="_blank" rel="noreferrer">Agreed terms (as jurors see them)</a></>}</p>
          </div>
          {party && order.conversation_id && <div className="card flush"><h3 className="pad">Chat with {other.name}</h3><Thread conversationId={order.conversation_id} compact /></div>}
        </aside>
      </div>
    </div>
  )
}
