import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Badge, Countdown, Empty, ErrorNote, Field, Money, ServiceCard, Spinner, Stars, Tabs } from '../components/ui'
import { Avatar } from '../components/ui'
import { del, fileUrl, post, put, uploadFile, type Json } from '../lib/api'
import { eth, plural, shortAddress, shortDate, toWei } from '../lib/format'
import { useApi, useRefresh } from '../lib/hooks'
import { useSession } from '../lib/session'
import { toast } from '../lib/toast'
import { ReviewItem } from './Browse'

export function DashboardPage() {
  const { user } = useSession()
  const { data, isLoading } = useApi('/dashboard')
  if (isLoading || !data) return <div className="container"><Spinner /></div>
  const side = (title: string, s: Json, moneyLabel: string, money: string) => (
    <div className="card">
      <h2>{title}</h2>
      <div className="stat-grid">
        <div><span className="big">{s.orders_active}</span><span className="muted small">In progress</span></div>
        <div><span className="big">{s.orders_pending}</span><span className="muted small">Awaiting action</span></div>
        <div><span className="big">{s.orders_completed}</span><span className="muted small">Completed</span></div>
        <div><span className="big"><Money wei={s.in_escrow_wei} /></span><span className="muted small">In escrow</span></div>
        <div><span className="big"><Money wei={money} /></span><span className="muted small">{moneyLabel}</span></div>
      </div>
    </div>
  )
  return (
    <div className="container">
      <h1>Welcome back, {user.name}</h1>
      <section>
        <h2>Needs your attention</h2>
        <div className="order-list">
          {data.todo.map((t: Json, i: number) => (
            <Link key={i} to={t.dispute_id ? `/disputes/${t.dispute_id}` : `/orders/${t.order_id}`} className="order-row">
              <span className="order-row-main"><strong>{t.label}</strong><span className="muted small">Order #{t.order_number} · {t.title}</span></span>
              <span className="order-row-side">{t.deadline && <span className="muted small">Due in <Countdown to={t.deadline} /></span>}<span className="accent">Open →</span></span>
            </Link>
          ))}
        </div>
        {!data.todo.length && <p className="muted">Nothing is waiting on you.</p>}
      </section>
      <div className="grid-2">
        {side('Selling', data.as_contractor, 'Earned', data.as_contractor.released_wei)}
        {side('Buying', data.as_client, 'Paid out', data.as_client.released_wei)}
      </div>
      <div className="card row between wrap gap">
        <div><h2>Your listings</h2><p className="muted">{plural(data.listings.count, 'listing')} · <Stars rating={data.listings.rating} count={data.listings.rating_count} /></p></div>
        <div className="row gap"><Link className="button ghost" to="/selling">Manage listings</Link><Link className="button" to="/selling/new">Create a listing</Link></div>
      </div>
    </div>
  )
}

export function MyListingsPage() {
  const { data, isLoading } = useApi('/services/mine')
  const refresh = useRefresh()
  const remove = async (listing: Json) => {
    if (!window.confirm(`Delete “${listing.title}”? Existing orders keep their terms.`)) return
    await del(`/services/${listing.id}`)
    toast('Listing deleted')
    refresh()
  }
  return (
    <div className="container">
      <div className="section-head"><h1>My listings</h1><Link className="button" to="/selling/new">Create a listing</Link></div>
      {isLoading && <Spinner />}
      <div className="order-list">
        {(data ?? []).map((l: Json) => (
          <div key={l.id} className="order-row">
            <span className="order-thumb">{l.cover_cid ? <img src={fileUrl(l.cover_cid)} alt="" /> : <span>—</span>}</span>
            <span className="order-row-main"><Link to={`/services/${l.id}`}><strong>{l.title}</strong></Link><span className="muted small">{l.category_name} · {l.subcategory_name}</span><span className="small"><Stars rating={l.rating} count={l.rating_count} compact /> · {plural(l.orders_completed, 'order')}</span></span>
            <span className="order-row-side"><Badge state={l.status} label={l.status === 'ACTIVE' ? 'Live' : 'Paused'} /><span>From <Money wei={l.min_price_wei} /></span><span className="row gap"><Link to={`/selling/${l.id}/edit`}>Edit</Link><button className="link danger-text" onClick={() => remove(l)}>Delete</button></span></span>
          </div>
        ))}
      </div>
      {data && !data.length && <Empty title="You have no listings yet">Describe a service, set up to three packages, and clients can order it. <Link to="/selling/new">Create your first listing</Link></Empty>}
    </div>
  )
}

const TIERS = ['basic', 'standard', 'premium'] as const
const TIER_NAMES = { basic: 'Basic', standard: 'Standard', premium: 'Premium' }
interface PackageDraft { enabled: boolean; name: string; description: string; price: string; days: string; revisions: string; features: string }
const blankPackage = (tier: (typeof TIERS)[number]): PackageDraft => ({ enabled: tier === 'basic', name: TIER_NAMES[tier], description: '', price: '', days: '3', revisions: '1', features: '' })

export function ListingEditorPage() {
  const { id } = useParams()
  const { user } = useSession()
  const navigate = useNavigate()
  const { data: categories } = useApi('/categories')
  const { data: existing } = useApi(id ? `/services/${id}` : null)
  const [form, setForm] = useState({ title: 'I will ', category: '', subcategory: '', description: '', tags: '', requirements: '', status: 'ACTIVE' })
  const [packages, setPackages] = useState<Record<string, PackageDraft>>({ basic: blankPackage('basic'), standard: blankPackage('standard'), premium: blankPackage('premium') })
  const [images, setImages] = useState<string[]>([])
  const [faqs, setFaqs] = useState<{ question: string; answer: string }[]>([])
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    if (!existing) return
    setForm({ title: existing.title, category: existing.category_slug, subcategory: existing.subcategory_slug, description: existing.description, tags: existing.tags.join(', '), requirements: existing.requirements ?? '', status: existing.status })
    setImages(existing.images)
    setFaqs(existing.faqs)
    const next: Record<string, PackageDraft> = { basic: blankPackage('basic'), standard: blankPackage('standard'), premium: blankPackage('premium') }
    for (const p of existing.packages) next[p.tier] = { enabled: true, name: p.name, description: p.description, price: eth(p.price_wei, 6), days: String(p.delivery_days), revisions: String(p.revisions), features: p.features.join('\n') }
    setPackages(next)
  }, [existing])
  const category = (categories ?? []).find((c: Json) => c.slug === form.category)
  const set = (key: keyof typeof form) => (event: { target: { value: string } }) => setForm({ ...form, [key]: event.target.value })
  const setPackage = (tier: string, patch: Partial<PackageDraft>) => setPackages({ ...packages, [tier]: { ...packages[tier], ...patch } })

  if (!user.username) return <div className="container narrow"><Empty title="Pick a username first">Clients find you by your username. <Link to="/settings">Set it in your settings</Link>, then come back.</Empty></div>
  if (id && existing && !existing.is_owner) return <div className="container narrow"><Empty title="This is not your listing" /></div>

  const save = async (event: FormEvent) => {
    event.preventDefault()
    const body: Json = {
      title: form.title, category_slug: form.category, subcategory_slug: form.subcategory, description: form.description,
      tags: form.tags.split(',').map((t) => t.trim()).filter(Boolean), images, requirements: form.requirements, status: form.status,
      faqs: faqs.filter((f) => f.question.trim() && f.answer.trim()), packages: [],
    }
    for (const tier of TIERS) {
      const p = packages[tier]
      if (!p.enabled) continue
      const price_wei = toWei(p.price)
      if (!price_wei) return setError(`${TIER_NAMES[tier]} package: enter a price in ETH, for example 0.05`)
      body.packages.push({ tier, name: p.name || TIER_NAMES[tier], description: p.description, price_wei, delivery_days: Number(p.days), revisions: Number(p.revisions), features: p.features.split('\n').map((f) => f.trim()).filter(Boolean) })
    }
    setSaving(true)
    setError(null)
    try {
      const saved = id ? await put(`/services/${id}`, body) : await post('/services', body)
      toast(id ? 'Listing updated' : 'Listing published')
      navigate(`/services/${saved.id}`)
    } catch (caught) {
      setError((caught as Error).message)
      setSaving(false)
    }
  }
  const addImage = async (file: File | undefined) => {
    if (!file) return
    try { setImages([...images, (await uploadFile(file)).cid]) } catch (caught) { toast((caught as Error).message, 'error') }
  }
  return (
    <div className="container narrow">
      <h1>{id ? 'Edit listing' : 'Create a listing'}</h1>
      <form className="stack" onSubmit={save}>
        <div className="card stack">
          <h2>Overview</h2>
          <Field label="Title" hint="Start with “I will…”, e.g. “I will design a minimalist logo”"><input required minLength={8} maxLength={120} value={form.title} onChange={set('title')} /></Field>
          <div className="grid-2">
            <Field label="Category"><select required value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value, subcategory: '' })}><option value="">Choose…</option>{(categories ?? []).map((c: Json) => <option key={c.slug} value={c.slug}>{c.name}</option>)}</select></Field>
            <Field label="Subcategory"><select required value={form.subcategory} onChange={set('subcategory')} disabled={!category}><option value="">Choose…</option>{(category?.subcategories ?? []).map((s: Json) => <option key={s.slug} value={s.slug}>{s.name}</option>)}</select></Field>
          </div>
          {category?.court && <p className="note">Disputes on orders from this listing are heard by the <strong>{category.court.name}</strong>.</p>}
          <Field label="Search tags" hint="Up to 8, comma-separated"><input value={form.tags} onChange={set('tags')} /></Field>
        </div>
        <div className="card stack">
          <h2>Packages</h2>
          <div className="package-editor">
            {TIERS.map((tier) => {
              const p = packages[tier]
              return (
                <fieldset key={tier} className={p.enabled ? '' : 'off'}>
                  <legend><label className="check"><input type="checkbox" checked={p.enabled} disabled={tier === 'basic'} onChange={(e) => setPackage(tier, { enabled: e.target.checked })} /> {TIER_NAMES[tier]}</label></legend>
                  {p.enabled && <>
                    <Field label="Name"><input value={p.name} maxLength={60} onChange={(e) => setPackage(tier, { name: e.target.value })} /></Field>
                    <Field label="What is included"><textarea rows={2} maxLength={400} value={p.description} onChange={(e) => setPackage(tier, { description: e.target.value })} /></Field>
                    <Field label="Price (ETH)"><input required inputMode="decimal" placeholder="0.05" value={p.price} onChange={(e) => setPackage(tier, { price: e.target.value })} /></Field>
                    <div className="grid-2"><Field label="Delivery (days)"><input required type="number" min={1} max={365} value={p.days} onChange={(e) => setPackage(tier, { days: e.target.value })} /></Field><Field label="Revisions"><input required type="number" min={0} max={99} value={p.revisions} onChange={(e) => setPackage(tier, { revisions: e.target.value })} /></Field></div>
                    <Field label="Features" hint="One per line"><textarea rows={3} value={p.features} onChange={(e) => setPackage(tier, { features: e.target.value })} /></Field>
                  </>}
                </fieldset>
              )
            })}
          </div>
        </div>
        <div className="card stack">
          <h2>Description</h2>
          <Field label="About this service"><textarea required minLength={20} rows={8} maxLength={10000} value={form.description} onChange={set('description')} /></Field>
          <Field label="What you need from the client" hint="Shown when a client places an order"><textarea rows={3} maxLength={3000} value={form.requirements} onChange={set('requirements')} /></Field>
          <div className="field"><span className="field-label">FAQ</span>
            {faqs.map((faq, index) => (
              <div key={index} className="stack tight faq-edit">
                <input aria-label="Question" placeholder="Question" value={faq.question} onChange={(e) => setFaqs(faqs.map((f, i) => (i === index ? { ...f, question: e.target.value } : f)))} />
                <textarea aria-label="Answer" rows={2} placeholder="Answer" value={faq.answer} onChange={(e) => setFaqs(faqs.map((f, i) => (i === index ? { ...f, answer: e.target.value } : f)))} />
                <button type="button" className="link" onClick={() => setFaqs(faqs.filter((_, i) => i !== index))}>Remove</button>
              </div>
            ))}
            {faqs.length < 10 && <button type="button" className="link" onClick={() => setFaqs([...faqs, { question: '', answer: '' }])}>+ Add a question</button>}
          </div>
        </div>
        <div className="card stack">
          <h2>Gallery</h2>
          <p className="muted">Up to 6 images. The first one is the cover shown in search results.</p>
          <div className="image-row">
            {images.map((cid, index) => <div key={cid} className="image-tile"><img src={fileUrl(cid)} alt={`Image ${index + 1}`} /><button type="button" aria-label={`Remove image ${index + 1}`} onClick={() => setImages(images.filter((c) => c !== cid))}>✕</button></div>)}
            {images.length < 6 && <label className="image-tile add">+ Add image<input type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml" hidden onChange={(e) => { addImage(e.target.files?.[0]); e.target.value = '' }} /></label>}
          </div>
        </div>
        <div className="card row between wrap gap">
          <label className="check"><input type="checkbox" checked={form.status === 'ACTIVE'} onChange={(e) => setForm({ ...form, status: e.target.checked ? 'ACTIVE' : 'PAUSED' })} /> Visible in search (uncheck to pause)</label>
          <div className="actions"><Link className="button ghost" to="/selling">Cancel</Link><button className="button" disabled={saving}>{saving ? 'Saving…' : id ? 'Save changes' : 'Publish listing'}</button></div>
        </div>
        {error && <div className="note note-error" role="alert">{error}</div>}
      </form>
    </div>
  )
}

export function ProfilePage() {
  const { handle } = useParams()
  const { user } = useSession()
  const navigate = useNavigate()
  const { data: profile, isLoading, error } = useApi(`/profiles/${handle}`)
  const [tab, setTab] = useState('services')
  if (isLoading) return <div className="container"><Spinner /></div>
  if (error || !profile) return <div className="container narrow"><ErrorNote error={error} /><Empty title="No such user" /></div>
  const own = user?.wallet_address === profile.wallet_address
  const contact = async () => {
    if (!user) return navigate('/login')
    const thread = await post('/conversations', { recipient: profile.wallet_address })
    navigate(`/inbox/${thread.id}`)
  }
  return (
    <div className="container">
      <div className="profile-layout">
        <aside className="card profile-card">
          <Avatar user={profile} size={96} />
          <h1>{profile.name}</h1>
          {profile.username && <span className="muted">@{profile.username}</span>}
          {profile.headline && <p>{profile.headline}</p>}
          <Stars rating={profile.stats.rating} count={profile.stats.rating_count} />
          {own ? <Link className="button ghost block" to="/settings">Edit profile</Link> : <button className="button block" onClick={contact}>Contact</button>}
          <dl className="facts wide">
            <div><dt>From</dt><dd>{profile.country ?? 'Not set'}</dd></div>
            <div><dt>Member since</dt><dd>{shortDate(profile.created_at)}</dd></div>
            <div><dt>Orders delivered</dt><dd>{profile.stats.orders_completed_as_seller}</dd></div>
            <div><dt>Orders bought</dt><dd>{profile.stats.orders_completed_as_client}</dd></div>
            <div><dt>Wallet</dt><dd><code title={profile.wallet_address}>{shortAddress(profile.wallet_address)}</code></dd></div>
          </dl>
          {profile.bio && <><h3>About</h3><p>{profile.bio}</p></>}
          {profile.languages.length > 0 && <><h3>Languages</h3><p>{profile.languages.map((l: Json) => `${l.language} (${l.level})`).join(', ')}</p></>}
          {profile.skills.length > 0 && <><h3>Skills</h3><div className="chips">{profile.skills.map((s: string) => <span key={s} className="chip">{s}</span>)}</div></>}
          {profile.education.length > 0 && <><h3>Education</h3>{profile.education.map((e: Json) => <p key={e.school} className="small">{e.degree}{e.degree && ', '}{e.school}{e.year ? ` (${e.year})` : ''}</p>)}</>}
          {profile.certifications.length > 0 && <><h3>Certifications</h3>{profile.certifications.map((c: Json) => <p key={c.name} className="small">{c.name}{c.issuer && `, ${c.issuer}`}{c.year ? ` (${c.year})` : ''}</p>)}</>}
          {profile.website && <p><a href={profile.website} target="_blank" rel="noreferrer noopener">{profile.website}</a></p>}
        </aside>
        <div>
          <Tabs value={tab} onChange={setTab} tabs={[['services', 'Services', profile.services.length], ['reviews', 'Reviews as contractor', profile.reviews.length], ['client', 'Reviews as client', profile.reviews_as_client.length]]} />
          {tab === 'services' && (profile.services.length ? <div className="service-grid three">{profile.services.map((s: Json) => <ServiceCard key={s.id} service={s} />)}</div> : <Empty title="No services listed">{own ? <Link to="/selling/new">Create a listing</Link> : 'This member is not offering services right now.'}</Empty>)}
          {tab === 'reviews' && (profile.reviews.length ? profile.reviews.map((r: Json) => <ReviewItem key={r.id} review={r} />) : <Empty title="No reviews yet" />)}
          {tab === 'client' && (profile.reviews_as_client.length ? profile.reviews_as_client.map((r: Json) => <ReviewItem key={r.id} review={r} />) : <Empty title="No reviews yet" />)}
        </div>
      </div>
    </div>
  )
}

export function SavedPage() {
  const { data, isLoading } = useApi('/favorites')
  const refresh = useRefresh()
  return (
    <div className="container">
      <h1>Saved services</h1>
      {isLoading && <Spinner />}
      <div className="service-grid">{(data ?? []).map((s: Json) => <ServiceCard key={s.id} service={s} onFavorite={async (service) => { await del(`/services/${service.id}/favorite`); refresh() }} />)}</div>
      {data && !data.length && <Empty title="Nothing saved yet">Tap the heart on a service to keep it here.</Empty>}
    </div>
  )
}
