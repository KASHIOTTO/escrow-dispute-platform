import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { MilestoneRows, milestonePayload, type MilestoneDraft } from '../components/MilestoneRows'
import { Badge, Empty, ErrorNote, Field, Modal, Money, ServiceCard, Spinner, Stars, UserLink } from '../components/ui'
import { del, fileUrl, post, put, type Json } from '../lib/api'
import { eth, ethLabel, plural, shortDate, toWei } from '../lib/format'
import { useApi, useRefresh } from '../lib/hooks'
import { useSession } from '../lib/session'
import { toast } from '../lib/toast'

const ICONS: Record<string, string> = {
  palette: 'M12 3a9 9 0 1 0 0 18c1 0 1.5-.8 1.5-1.5 0-1-1-1.3-1-2.3 0-.8.7-1.2 1.5-1.2H16a5 5 0 0 0 5-5c0-4.4-4-8-9-8ZM7.5 12a1 1 0 1 1 0-2 1 1 0 0 1 0 2Zm3-4a1 1 0 1 1 0-2 1 1 0 0 1 0 2Zm5 0a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z',
  code: 'm8 7-5 5 5 5M16 7l5 5-5 5M14 4l-4 16', megaphone: 'M3 10v4h3l6 4V6l-6 4H3Zm13-2a5 5 0 0 1 0 8M19 5a9 9 0 0 1 0 14',
  film: 'M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4', pen: 'm4 20 4-1L20 7l-3-3L5 16l-1 4Zm11-14 3 3',
  music: 'M9 18V5l11-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0Zm11-2a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  briefcase: 'M3 8h18v12H3zM8 8V5h8v3M3 13h18', chart: 'M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3',
  sparkles: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3ZM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z',
  database: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3Zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  camera: 'M4 8h3l2-3h6l2 3h3v11H4V8Zm8 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z', compass: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm3.5-12.5-2 5-5 2 2-5 5-2Z',
}

function CategoryIcon({ name }: { name: string }) {
  return <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[name] ?? ICONS.compass} /></svg>
}

/** Toggle "saved" on a listing (sends the visitor to sign in first). */
function useFavorite() {
  const { user } = useSession()
  const refresh = useRefresh()
  const navigate = useNavigate()
  return async (service: Json) => {
    if (!user) return navigate('/login')
    await (service.is_favorite ? del(`/services/${service.id}/favorite`) : put(`/services/${service.id}/favorite`))
    refresh()
  }
}

export function HomePage() {
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const { data: categories } = useApi('/categories')
  const { data: popular, isLoading } = useApi('/services?limit=8')
  const favorite = useFavorite()
  return (
    <>
      <section className="hero">
        <div className="hero-inner">
          <h1>Hire talent. Pay per milestone.<br /><span>Get a fair hearing if it goes wrong.</span></h1>
          <p>On Pact every milestone sits in an escrow contract until the work is approved. If you and the other side disagree, a jury of staked peers from the right field decides.</p>
          <form className="hero-search" onSubmit={(event: FormEvent) => { event.preventDefault(); navigate(`/search?q=${encodeURIComponent(text)}`) }}>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Try “logo design” or “smart contract”" aria-label="Search services" />
            <button className="button">Search</button>
          </form>
          <div className="hero-tags">
            <span>Popular:</span>
            {['logo', 'React', 'video editing', 'voice-over', 'Solidity'].map((tag) => <Link key={tag} to={`/search?q=${encodeURIComponent(tag)}`}>{tag}</Link>)}
          </div>
        </div>
      </section>
      <div className="container">
        <section>
          <h2>Browse by category</h2>
          <div className="category-grid">
            {(categories ?? []).map((c: Json) => (
              <Link key={c.slug} to={`/category/${c.slug}`} className="category-tile">
                <CategoryIcon name={c.icon} />
                <strong>{c.name}</strong>
                <span className="muted small">{plural(c.service_count, 'service')}</span>
              </Link>
            ))}
          </div>
        </section>
        <section className="how">
          <h2>How Pact works</h2>
          <div className="how-grid">
            <div><span className="step-number">1</span><h3>Agree on milestones</h3><p>Order a listing or get a custom offer. Split the work into milestones, each with its own price and deadline.</p></div>
            <div><span className="step-number">2</span><h3>Fund one step at a time</h3><p>The client locks only the next milestone in the escrow contract. It is released on approval, or automatically if the client stays silent.</p></div>
            <div><span className="step-number">3</span><h3>Disputes go to a jury</h3><p>Either side can dispute a delivery. Jurors who staked in that category's court review the evidence and vote in secret.</p></div>
          </div>
        </section>
        <section>
          <div className="section-head"><h2>Popular services</h2><Link to="/search">See all</Link></div>
          {isLoading ? <Spinner /> : (
            <div className="service-grid">
              {(popular?.items ?? []).map((s: Json) => <ServiceCard key={s.id} service={s} onFavorite={favorite} />)}
            </div>
          )}
          {popular && !popular.items.length && <Empty title="No listings yet">Be the first: <Link to="/selling/new">offer a service</Link>.</Empty>}
        </section>
      </div>
    </>
  )
}

const SORTS: [string, string][] = [['recommended', 'Recommended'], ['rating', 'Best rated'], ['newest', 'Newest'], ['price_asc', 'Price: low to high'], ['price_desc', 'Price: high to low']]

export function SearchPage() {
  const { category, subcategory } = useParams()
  const [params, setParams] = useSearchParams()
  const [limit, setLimit] = useState(24)
  const { data: categories } = useApi('/categories')
  const favorite = useFavorite()
  const q = params.get('q') ?? ''
  const sort = params.get('sort') ?? 'recommended'
  const maxDays = params.get('max_days') ?? ''
  const maxPrice = params.get('max_price') ?? ''
  const query = new URLSearchParams({ sort, limit: String(limit) })
  if (q) query.set('q', q)
  if (category) query.set('category', category)
  if (subcategory) query.set('subcategory', subcategory)
  if (maxDays) query.set('max_days', maxDays)
  const maxWei = maxPrice ? toWei(maxPrice) : null
  if (maxWei) query.set('max_price_wei', maxWei)
  const { data, isLoading, error } = useApi(`/services?${query}`)
  const current = (categories ?? []).find((c: Json) => c.slug === category)
  const sub = current?.subcategories.find((s: Json) => s.slug === subcategory)
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }
  return (
    <div className="container">
      <nav className="crumbs" aria-label="Breadcrumb">
        <Link to="/search">All services</Link>
        {current && <><span>›</span><Link to={`/category/${current.slug}`}>{current.name}</Link></>}
        {sub && <><span>›</span><span>{sub.name}</span></>}
      </nav>
      <h1>{q ? `Results for “${q}”` : sub?.name ?? current?.name ?? 'Explore services'}</h1>
      {current && !q && <p className="muted">{current.tagline} Disputes in this category are heard by the <Link to="/courts">{current.court?.name}</Link>.</p>}
      {current && (
        <div className="chips">
          <Link to={`/category/${current.slug}`} className={!subcategory ? 'chip active' : 'chip'}>All</Link>
          {current.subcategories.map((s: Json) => (
            <Link key={s.slug} to={`/category/${current.slug}/${s.slug}`} className={s.slug === subcategory ? 'chip active' : 'chip'}>{s.name}{s.service_count ? ` (${s.service_count})` : ''}</Link>
          ))}
        </div>
      )}
      <div className="filters">
        <label>Delivery
          <select value={maxDays} onChange={(e) => set('max_days', e.target.value)}>
            <option value="">Any time</option><option value="1">Within 1 day</option><option value="3">Up to 3 days</option><option value="7">Up to 7 days</option><option value="14">Up to 14 days</option>
          </select>
        </label>
        <label>Budget (ETH)
          <input inputMode="decimal" placeholder="Max" defaultValue={maxPrice} onBlur={(e) => set('max_price', e.target.value.trim())} onKeyDown={(e) => e.key === 'Enter' && set('max_price', (e.target as HTMLInputElement).value.trim())} />
        </label>
        <span className="spacer" />
        <span className="muted">{data ? plural(data.total, 'service') : ''}</span>
        <label>Sort by
          <select value={sort} onChange={(e) => set('sort', e.target.value)}>{SORTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
        </label>
      </div>
      <ErrorNote error={error} />
      {isLoading ? <Spinner /> : (
        <div className="service-grid">
          {(data?.items ?? []).map((s: Json) => <ServiceCard key={s.id} service={s} onFavorite={favorite} />)}
        </div>
      )}
      {data && !data.items.length && <Empty title="No services match">Try a broader search, another category, or remove a filter.</Empty>}
      {data && data.total > data.items.length && <div className="center"><button className="button ghost" onClick={() => setLimit(limit + 24)}>Show more</button></div>}
    </div>
  )
}

function OrderModal({ service, tier, onClose }: { service: Json; tier: string; onClose: () => void }) {
  const navigate = useNavigate()
  const pack = service.packages.find((p: Json) => p.tier === tier)
  const [requirements, setRequirements] = useState('')
  const [split, setSplit] = useState(false)
  const [rows, setRows] = useState<MilestoneDraft[]>([
    { title: 'First half', description: '', amount: eth(BigInt(pack.price_wei) / 2n, 6), days: String(Math.max(1, Math.ceil(pack.delivery_days / 2))) },
    { title: 'Final delivery', description: '', amount: eth(BigInt(pack.price_wei) - BigInt(pack.price_wei) / 2n, 6), days: String(Math.max(1, Math.floor(pack.delivery_days / 2))) },
  ])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const body: Json = { service_id: service.id, package_tier: tier, requirements }
    if (split) {
      const parsed = milestonePayload(rows)
      if (parsed.error) return setError(parsed.error)
      body.milestones = parsed.items
    }
    setBusy(true)
    try {
      const order = await post('/orders', body)
      toast('Request sent. The contractor has been notified.')
      navigate(`/orders/${order.id}`)
    } catch (caught) {
      setError((caught as Error).message)
      setBusy(false)
    }
  }
  return (
    <Modal title="Request this order" onClose={onClose} wide>
      <form onSubmit={submit} className="stack">
        <div className="summary-line"><strong>{service.title}</strong><span>{pack.name} · <Money wei={pack.price_wei} /> · {plural(pack.delivery_days, 'day')}</span></div>
        <Field label="What do you need?" hint={service.requirements || 'Describe the work, your audience and any references.'}>
          <textarea rows={5} required value={requirements} onChange={(e) => setRequirements(e.target.value)} maxLength={5000} />
        </Field>
        <label className="check"><input type="checkbox" checked={split} onChange={(e) => setSplit(e.target.checked)} /> Split the work into milestones (you fund one at a time)</label>
        {split && <MilestoneRows rows={rows} onChange={setRows} />}
        <p className="note">Nothing is charged now. Once {service.seller.name} accepts, you fund the first milestone into escrow from the order page. More milestones can be added under the same agreement later.</p>
        {error && <div className="note note-error" role="alert">{error}</div>}
        <div className="actions"><button type="button" className="button ghost" onClick={onClose}>Cancel</button><button className="button" disabled={busy}>{busy ? 'Sending…' : 'Send request'}</button></div>
      </form>
    </Modal>
  )
}

export function ServicePage() {
  const { id } = useParams()
  const { user } = useSession()
  const navigate = useNavigate()
  const { data: service, isLoading, error } = useApi(`/services/${id}`)
  const [tier, setTier] = useState<string | null>(null)
  const [ordering, setOrdering] = useState(false)
  const [image, setImage] = useState(0)
  const favorite = useFavorite()
  if (isLoading) return <div className="container"><Spinner /></div>
  if (error || !service) return <div className="container narrow"><Empty title="Listing not found">It may have been paused or removed.</Empty></div>
  const active = service.packages.find((p: Json) => p.tier === tier) ?? service.packages[0]
  const requireLogin = (then: () => void) => (user ? then() : navigate(`/login?next=/services/${service.id}`))
  const contact = () => requireLogin(async () => {
    const thread = await post('/conversations', { recipient: service.seller.wallet_address, service_id: service.id })
    navigate(`/inbox/${thread.id}`)
  })
  const total = Object.values(service.rating_breakdown as Record<string, number>).reduce((a, b) => a + b, 0)
  return (
    <div className="container">
      <nav className="crumbs" aria-label="Breadcrumb">
        <Link to={`/category/${service.category_slug}`}>{service.category_name}</Link><span>›</span>
        <Link to={`/category/${service.category_slug}/${service.subcategory_slug}`}>{service.subcategory_name}</Link>
      </nav>
      <div className="service-layout">
        <div className="service-main">
          <h1>{service.title}</h1>
          <div className="row wrap gap">
            <UserLink user={service.seller} size={40} sub={service.seller.headline} />
            <Stars rating={service.rating} count={service.rating_count} />
            <span className="muted">{plural(service.orders_completed, 'order')} completed</span>
            {service.status !== 'ACTIVE' && <Badge state={service.status} />}
          </div>
          {service.images.length > 0 && (
            <div className="gallery">
              <img src={fileUrl(service.images[image] ?? service.images[0])} alt={`${service.title}, image ${image + 1}`} />
              {service.images.length > 1 && <div className="thumbs">{service.images.map((cid: string, i: number) => <button key={cid} className={i === image ? 'active' : ''} onClick={() => setImage(i)} aria-label={`Image ${i + 1}`}><img src={fileUrl(cid)} alt="" /></button>)}</div>}
            </div>
          )}
          <section><h2>About this service</h2><p className="prose">{service.description}</p>
            {service.tags.length > 0 && <div className="chips">{service.tags.map((t: string) => <Link key={t} className="chip" to={`/search?q=${encodeURIComponent(t)}`}>{t}</Link>)}</div>}
          </section>
          {service.packages.length > 1 && (
            <section><h2>Compare packages</h2>
              <div className="table-scroll"><table className="compare">
                <thead><tr><th />{service.packages.map((p: Json) => <th key={p.tier}>{p.name}<br /><Money wei={p.price_wei} /></th>)}</tr></thead>
                <tbody>
                  <tr><td>Includes</td>{service.packages.map((p: Json) => <td key={p.tier}>{p.description}</td>)}</tr>
                  <tr><td>Delivery</td>{service.packages.map((p: Json) => <td key={p.tier}>{plural(p.delivery_days, 'day')}</td>)}</tr>
                  <tr><td>Revisions</td>{service.packages.map((p: Json) => <td key={p.tier}>{p.revisions}</td>)}</tr>
                </tbody>
              </table></div>
            </section>
          )}
          {service.faqs.length > 0 && <section><h2>FAQ</h2>{service.faqs.map((f: Json) => <details key={f.question} className="faq"><summary>{f.question}</summary><p>{f.answer}</p></details>)}</section>}
          <section><h2>About the contractor</h2>
            <div className="seller-card">
              <UserLink user={service.seller} size={56} sub={service.seller.headline} />
              <dl className="facts">
                <div><dt>From</dt><dd>{service.seller.country ?? 'Not set'}</dd></div>
                <div><dt>Member since</dt><dd>{shortDate(service.seller.created_at)}</dd></div>
                <div><dt>Rating</dt><dd><Stars rating={service.seller_profile.rating} count={service.seller_profile.rating_count} /></dd></div>
                <div><dt>Orders completed</dt><dd>{service.seller_profile.orders_completed}</dd></div>
              </dl>
              {service.seller_profile.bio && <p>{service.seller_profile.bio}</p>}
              <button className="button ghost" onClick={contact} disabled={service.is_owner}>Contact {service.seller.name}</button>
            </div>
          </section>
          <section><h2>Reviews</h2>
            {total > 0 && <div className="breakdown">{[5, 4, 3, 2, 1].map((n) => <div key={n}><span>{n} ★</span><span className="bar"><span style={{ width: `${(100 * (service.rating_breakdown[n] ?? 0)) / total}%` }} /></span><span className="muted">{service.rating_breakdown[n] ?? 0}</span></div>)}</div>}
            {service.reviews.map((r: Json) => <ReviewItem key={r.id} review={r} />)}
            {!service.reviews.length && <p className="muted">No reviews yet. Reviews can only be left after an order is completed through escrow.</p>}
          </section>
        </div>
        <aside className="package-box">
          <div className="package-tabs" role="tablist">{service.packages.map((p: Json) => <button key={p.tier} role="tab" aria-selected={p.tier === active.tier} className={p.tier === active.tier ? 'active' : ''} onClick={() => setTier(p.tier)}>{p.name}</button>)}</div>
          <div className="package-body">
            <div className="package-price"><Money wei={active.price_wei} /></div>
            <p>{active.description}</p>
            <div className="package-meta"><span>⏱ {plural(active.delivery_days, 'day')} delivery</span><span>↻ {plural(active.revisions, 'revision')}</span></div>
            <ul className="ticks">{active.features.map((f: string) => <li key={f}>{f}</li>)}</ul>
            {service.is_owner ? <Link className="button block" to={`/selling/${service.id}/edit`}>Edit listing</Link>
              : <button className="button block" onClick={() => requireLogin(() => setOrdering(true))}>Continue ({ethLabel(active.price_wei)})</button>}
            {!service.is_owner && <button className="button ghost block" onClick={contact}>Contact contractor</button>}
            <button className="link block" onClick={() => favorite(service)}>{service.is_favorite ? '♥ Saved' : '♡ Save for later'}</button>
          </div>
          <div className="package-foot"><strong>Protected by escrow.</strong> Funds are released per milestone. Disputes are heard by the <Link to="/courts">{service.court.name}</Link>.</div>
        </aside>
      </div>
      {ordering && <OrderModal service={service} tier={active.tier} onClose={() => setOrdering(false)} />}
    </div>
  )
}

export function ReviewItem({ review }: { review: Json }) {
  return (
    <div className="review">
      <UserLink user={review.reviewer} size={32} sub={review.reviewer.country} />
      <div className="row gap"><Stars rating={review.rating} /><span className="muted small">{shortDate(review.created_at)}</span></div>
      {review.comment && <p>{review.comment}</p>}
      {review.service_title && <span className="muted small">{review.service_title}</span>}
    </div>
  )
}
