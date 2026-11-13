import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { MilestoneRows, emptyMilestone, milestonePayload, type MilestoneDraft } from '../components/MilestoneRows'
import { Avatar, Badge, Empty, Field, FileChip, Modal, Money, Spinner } from '../components/ui'
import { post, uploadFile, type Json } from '../lib/api'
import { dateTime, timeAgo } from '../lib/format'
import { useApi, useRefresh } from '../lib/hooks'
import { useSession } from '../lib/session'
import { toast } from '../lib/toast'

/** Message list + composer for one conversation (the inbox thread and the order page chat). */
export function Thread({ conversationId, compact }: { conversationId: string; compact?: boolean }) {
  const { user } = useSession()
  const refresh = useRefresh()
  const { data, isLoading } = useApi(`/conversations/${conversationId}/messages`, { refetchInterval: 15_000 })
  const [text, setText] = useState('')
  const [files, setFiles] = useState<Json[]>([])
  const [sending, setSending] = useState(false)
  const list = useRef<HTMLDivElement>(null)
  const count = data?.items.length ?? 0
  useEffect(() => {
    // Scroll the message list itself (not the page) to the newest message.
    if (list.current) list.current.scrollTop = list.current.scrollHeight
    if (count) post(`/conversations/${conversationId}/read`).then(refresh).catch(() => undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [count, conversationId])
  const send = async (event: FormEvent) => {
    event.preventDefault()
    if (!text.trim() && !files.length) return
    setSending(true)
    try {
      await post(`/conversations/${conversationId}/messages`, { body: text, attachments: files })
      setText('')
      setFiles([])
      await refresh()
    } catch (caught) {
      toast((caught as Error).message, 'error')
    } finally {
      setSending(false)
    }
  }
  const attach = async (file: File | undefined) => {
    if (!file) return
    try {
      const pinned = await uploadFile(file)
      setFiles([...files, { cid: pinned.cid, filename: pinned.filename ?? file.name, content_type: pinned.content_type, size_bytes: pinned.size_bytes }])
    } catch (caught) {
      toast((caught as Error).message, 'error')
    }
  }
  return (
    <div className={`thread ${compact ? 'thread-compact' : ''}`}>
      <div className="thread-messages" aria-live="polite" ref={list}>
        {isLoading && <Spinner />}
        {(data?.items ?? []).map((m: Json) =>
          m.kind === 'system' ? (
            <div key={m.id} className="message-system"><span>{m.body}</span><time>{dateTime(m.created_at)}</time></div>
          ) : (
            <div key={m.id} className={`message ${m.sender?.wallet_address === user.wallet_address ? 'mine' : ''}`}>
              {m.sender && <Avatar user={m.sender} size={28} />}
              <div className="bubble">
                {m.kind === 'offer' && (
                  <div className="offer-card">
                    <strong>Custom offer: {m.data.title}</strong>
                    <span><Money wei={m.data.total_wei} /> · {m.data.milestones} milestone{m.data.milestones === 1 ? '' : 's'}</span>
                    <Link className="button small" to={`/orders/${m.data.order_id}`}>View offer</Link>
                  </div>
                )}
                {m.body && <p>{m.body}</p>}
                {m.attachments.map((a: Json) => <FileChip key={a.cid} cid={a.cid} name={a.filename} size={a.size_bytes} />)}
                <time>{dateTime(m.created_at)}</time>
              </div>
            </div>
          ),
        )}
        {data && !data.items.length && <p className="muted center">No messages yet. Say hello.</p>}
      </div>
      <form className="composer" onSubmit={send}>
        {files.length > 0 && <div className="row wrap gap">{files.map((f) => <span key={f.cid} className="file-chip">📎 {f.filename} <button type="button" aria-label={`Remove ${f.filename}`} onClick={() => setFiles(files.filter((x) => x.cid !== f.cid))}>✕</button></span>)}</div>}
        <div className="row gap">
          <label className="icon-button" title="Attach a file">📎<input type="file" hidden onChange={(e) => { attach(e.target.files?.[0]); e.target.value = '' }} /></label>
          <textarea rows={1} value={text} placeholder="Write a message" aria-label="Message" maxLength={5000}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); e.currentTarget.form?.requestSubmit() } }} />
          <button className="button" disabled={sending || (!text.trim() && !files.length)}>Send</button>
        </div>
      </form>
    </div>
  )
}

function OfferModal({ conversation, onClose }: { conversation: Json; onClose: () => void }) {
  const navigate = useNavigate()
  const { data: listings } = useApi('/services/mine')
  const [title, setTitle] = useState(conversation.service?.title ?? '')
  const [description, setDescription] = useState('')
  const [serviceId, setServiceId] = useState<string>(conversation.service?.id ?? '')
  const [rows, setRows] = useState<MilestoneDraft[]>([emptyMilestone()])
  const [error, setError] = useState<string | null>(null)
  const mine = (listings ?? []).filter((l: Json) => l.status === 'ACTIVE')
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const parsed = milestonePayload(rows)
    if (parsed.error) return setError(parsed.error)
    try {
      const order = await post('/orders/offers', {
        client: conversation.other.wallet_address, title, description, milestones: parsed.items,
        service_id: mine.some((l: Json) => l.id === serviceId) ? serviceId : null,
      })
      toast('Offer sent')
      navigate(`/orders/${order.id}`)
    } catch (caught) {
      setError((caught as Error).message)
    }
  }
  return (
    <Modal title={`Custom offer for ${conversation.other.name}`} onClose={onClose} wide>
      <form className="stack" onSubmit={submit}>
        <Field label="Offer title"><input required minLength={4} maxLength={160} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <Field label="What you will deliver"><textarea required rows={4} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={5000} /></Field>
        {mine.length > 0 && (
          <Field label="Related listing" hint="Decides the category, and with it the court that hears disputes.">
            <select value={serviceId} onChange={(e) => setServiceId(e.target.value)}><option value="">None (general court)</option>{mine.map((l: Json) => <option key={l.id} value={l.id}>{l.title}</option>)}</select>
          </Field>
        )}
        <div className="field"><span className="field-label">Milestones</span><MilestoneRows rows={rows} onChange={setRows} /></div>
        {error && <div className="note note-error" role="alert">{error}</div>}
        <div className="actions"><button type="button" className="button ghost" onClick={onClose}>Cancel</button><button className="button">Send offer</button></div>
      </form>
    </Modal>
  )
}

export function InboxPage() {
  const { id } = useParams()
  const { data: conversations, isLoading } = useApi('/conversations', { refetchInterval: 20_000 })
  const { data: opened } = useApi(id ? `/conversations/${id}` : null)
  const [offering, setOffering] = useState(false)
  const active = (conversations ?? []).find((c: Json) => c.id === id) ?? opened
  return (
    <div className="container">
      <h1>Inbox</h1>
      <div className="inbox">
        <aside className="inbox-list" aria-label="Conversations">
          {isLoading && <Spinner />}
          {(conversations ?? []).map((c: Json) => (
            <Link key={c.id} to={`/inbox/${c.id}`} className={`inbox-item ${c.id === id ? 'active' : ''}`}>
              <Avatar user={c.other} size={40} />
              <span className="inbox-item-text">
                <span className="row between"><strong>{c.other.name}</strong><span className="muted small">{timeAgo(c.last_message_at)}</span></span>
                {c.order && <span className="small accent">Order #{c.order.order_number}</span>}
                <span className="muted small clip">{c.last_message?.mine ? 'You: ' : ''}{c.last_message?.body}</span>
              </span>
              {c.unread > 0 && <span className="pill hot">{c.unread}</span>}
            </Link>
          ))}
          {conversations && !conversations.length && <p className="muted pad">No conversations yet. Use “Contact contractor” on a listing to start one.</p>}
        </aside>
        <section className="inbox-thread">
          {active ? (
            <>
              <header className="thread-head">
                <Link to={`/u/${active.other.username || active.other.wallet_address}`} className="user-link"><Avatar user={active.other} size={36} /><span><span className="user-name">{active.other.name}</span><span className="user-sub">{active.other.headline}</span></span></Link>
                <span className="spacer" />
                {active.order ? <Link className="button ghost small" to={`/orders/${active.order.id}`}>Order #{active.order.order_number} <Badge state={active.order.status} /></Link>
                  : <button className="button ghost small" onClick={() => setOffering(true)}>Create an offer</button>}
              </header>
              {active.service && !active.order && <Link to={`/services/${active.service.id}`} className="thread-context">About: {active.service.title}</Link>}
              <Thread conversationId={active.id} />
            </>
          ) : <Empty title="Select a conversation">Messages with clients and contractors, and the chat of each order, live here.</Empty>}
        </section>
      </div>
      {offering && active && <OfferModal conversation={active} onClose={() => setOffering(false)} />}
    </div>
  )
}

export function NotificationsPage() {
  const { data, isLoading } = useApi('/notifications?limit=100')
  const refresh = useRefresh()
  const navigate = useNavigate()
  const open = async (item: Json) => {
    if (!item.read_at) await post('/notifications/read', { ids: [item.id] }).catch(() => undefined)
    refresh()
    if (item.link) navigate(item.link)
  }
  return (
    <div className="container narrow">
      <div className="section-head"><h1>Notifications</h1><button className="link" onClick={async () => { await post('/notifications/read', {}); refresh() }}>Mark all read</button></div>
      {isLoading && <Spinner />}
      <div className="card flush">
        {(data?.items ?? []).map((item: Json) => (
          <button key={item.id} className={`notification ${item.read_at ? '' : 'unread'}`} onClick={() => open(item)}>
            <strong>{item.title}</strong><span>{item.body}</span><span className="muted small">{timeAgo(item.created_at)}</span>
          </button>
        ))}
      </div>
      {data && !data.items.length && <Empty title="No notifications">Order, milestone and dispute updates will appear here.</Empty>}
    </div>
  )
}
