import { useEffect, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { fileUrl, type Json } from '../lib/api'
import { countdown, ethLabel, fileSize, stateLabel } from '../lib/format'
import { useNow } from '../lib/hooks'

// Initials avatars use the logo's blues and violets; uploaded photos are shown as they are.
const AVATAR_COLORS = ['#466BF5', '#716DF5', '#5A7CF7', '#8A86F7', '#3A5BE0', '#6A5FE0', '#849EF7', '#A1A5FA']

export function Avatar({ user, size = 36 }: { user: Json; size?: number }) {
  const name: string = user?.name || user?.username || user?.wallet_address || '?'
  const initials = name.startsWith('0x')
    ? name.slice(2, 4).toUpperCase()
    : name.split(/[\s_.-]+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase()
  const seed = (user?.wallet_address ?? name).split('').reduce((sum: number, ch: string) => sum + ch.charCodeAt(0), 0)
  const style = { width: size, height: size, fontSize: size * 0.4, background: AVATAR_COLORS[seed % AVATAR_COLORS.length] }
  if (user?.avatar_cid) return <img className="avatar" style={style} src={fileUrl(user.avatar_cid)} alt="" />
  return <span className="avatar" style={style} aria-hidden="true">{initials}</span>
}

const isOnline = (user: Json) => !!user?.last_seen_at && Date.now() - Date.parse(user.last_seen_at) < 5 * 60_000

export function UserLink({ user, size = 28, sub }: { user: Json; size?: number; sub?: ReactNode }) {
  const handle = user?.username || user?.wallet_address
  return (
    <Link to={`/u/${handle}`} className="user-link">
      <span className="avatar-wrap">
        <Avatar user={user} size={size} />
        {isOnline(user) && <span className="online-dot" title="Online" />}
      </span>
      <span>
        <span className="user-name">{user?.name}</span>
        {sub && <span className="user-sub">{sub}</span>}
      </span>
    </Link>
  )
}

export function Stars({ rating, count, compact }: { rating: number | null; count?: number; compact?: boolean }) {
  if (rating === null || rating === undefined) return <span className="muted small">{compact ? 'New' : 'No reviews yet'}</span>
  return (
    <span className="stars" title={`${rating} out of 5`}>
      <span className="star">★</span>
      <strong>{rating.toFixed(1)}</strong>
      {count !== undefined && <span className="muted">({count})</span>}
    </span>
  )
}

export function StarPicker({ value, onChange }: { value: number; onChange: (value: number) => void }) {
  return (
    <span className="star-picker" role="radiogroup" aria-label="Rating">
      {[1, 2, 3, 4, 5].map((n) => (
        <button key={n} type="button" role="radio" aria-checked={value === n} aria-label={`${n} star${n > 1 ? 's' : ''}`}
          className={n <= value ? 'on' : ''} onClick={() => onChange(n)}>★</button>
      ))}
    </span>
  )
}

const TONES: Record<string, string> = {
  REQUESTED: 'warn', OFFERED: 'warn', ACCEPTED: 'warn', AGREED: 'warn', PROPOSED: 'warn', ACTIVE: 'info',
  DEPOSITED: 'info', SUBMITTED: 'violet', IN_DISPUTE: 'danger', DISPUTED: 'danger', COMPLETED: 'ok', APPROVED: 'ok',
  RESOLVED: 'ok', REFUNDED: 'muted', DECLINED: 'muted', CANCELLED: 'muted', WITHDRAWN: 'muted', PAUSED: 'muted',
  COMMIT: 'info', REVEAL: 'violet', APPEAL: 'warn', EXECUTION: 'warn', WAITING: 'warn',
}

export function Badge({ state, label }: { state: string; label?: string }) {
  return <span className={`badge tone-${TONES[state] ?? 'muted'}`} data-state={state}>{label ?? stateLabel(state)}</span>
}

export function Money({ wei, className }: { wei: string | number | bigint | null | undefined; className?: string }) {
  return <span className={`money ${className ?? ''}`}>{ethLabel(wei)}</span>
}

export function Countdown({ to, done = 'now' }: { to: string | null | undefined; done?: string }) {
  const now = useNow()
  return <span className="countdown">{countdown(to, now) || done}</span>
}

export function Spinner({ label }: { label?: string }) {
  return <div className="spinner-row" role="status"><span className="spinner" />{label ?? 'Loading…'}</div>
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><h3>{title}</h3>{children && <div className="muted">{children}</div>}</div>
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  return <div className="note note-error" role="alert">{(error as Error).message ?? String(error)}</div>
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="modal-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div className={`modal ${wide ? 'modal-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}>
        <header><h2>{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close">✕</button></header>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  )
}

export function FileChip({ cid, name, size }: { cid: string; name?: string | null; size?: number | null }) {
  return (
    <a className="file-chip" href={fileUrl(cid)} target="_blank" rel="noreferrer">
      <span aria-hidden="true">📎</span> {name || `${cid.slice(0, 10)}…`} {size ? <span className="muted">{fileSize(size)}</span> : null}
    </a>
  )
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  )
}

export function Tabs({ tabs, value, onChange }: { tabs: [string, string, number?][]; value: string; onChange: (value: string) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([key, label, count]) => (
        <button key={key} role="tab" aria-selected={value === key} className={value === key ? 'active' : ''} onClick={() => onChange(key)}>
          {label}{count ? <span className="tab-count">{count}</span> : null}
        </button>
      ))}
    </div>
  )
}

export function ServiceCard({ service, onFavorite }: { service: Json; onFavorite?: (service: Json) => void }) {
  return (
    <article className="service-card">
      <Link to={`/services/${service.id}`} className="cover" aria-label={service.title}>
        {service.cover_cid ? <img src={fileUrl(service.cover_cid)} alt="" loading="lazy" /> : <span className="cover-fallback">{service.category_name}</span>}
      </Link>
      {onFavorite && (
        <button className={`heart ${service.is_favorite ? 'on' : ''}`} onClick={() => onFavorite(service)}
          aria-label={service.is_favorite ? 'Remove from saved' : 'Save'} aria-pressed={service.is_favorite}>♥</button>
      )}
      <div className="service-card-body">
        <UserLink user={service.seller} size={26} />
        <Link to={`/services/${service.id}`} className="service-title">{service.title}</Link>
        <Stars rating={service.rating} count={service.rating_count} compact />
        <div className="service-price"><span className="muted small">From</span> <Money wei={service.min_price_wei} /></div>
      </div>
    </article>
  )
}
