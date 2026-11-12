import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { post, type Json } from '../lib/api'
import { timeAgo } from '../lib/format'
import { useApi, useLiveUpdates, useRefresh } from '../lib/hooks'
import { useSession } from '../lib/session'
import { dismiss, toast, useToasts } from '../lib/toast'
import { DemoSwitcher } from './DemoAccounts'
import { Avatar } from './ui'

function ThemeToggle() {
  const [light, setLight] = useState(() => document.documentElement.dataset.theme === 'light')
  const toggle = () => {
    const next = !light
    setLight(next)
    if (next) document.documentElement.dataset.theme = 'light'
    else delete document.documentElement.dataset.theme
    try {
      localStorage.setItem('pact.theme', next ? 'light' : 'dark')
    } catch {
      /* preference lasts for this page only */
    }
  }
  return (
    <button className="icon-button theme-toggle" onClick={toggle} aria-label={light ? 'Switch to dark mode' : 'Switch to light mode'} title={light ? 'Dark mode' : 'Light mode'}>
      {light ? '☾' : '☀'}
    </button>
  )
}

export function Logo() {
  return (
    <Link to="/" className="logo" aria-label="Pact home">
      <img src="/pact-logo.png" alt="" width="34" height="33" />
      <span>Pact</span>
    </Link>
  )
}

function useOutsideClose(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) close()
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, close])
  return ref
}

function Bell({ count }: { count: number }) {
  const [open, setOpen] = useState(false)
  const ref = useOutsideClose(open, () => setOpen(false))
  const refresh = useRefresh()
  const navigate = useNavigate()
  const { data } = useApi(open ? '/notifications?limit=12' : null)
  const openItem = async (item: Json) => {
    setOpen(false)
    if (!item.read_at) await post('/notifications/read', { ids: [item.id] }).catch(() => undefined)
    refresh()
    if (item.link) navigate(item.link)
  }
  return (
    <div className="menu-anchor" ref={ref}>
      <button className="icon-button" onClick={() => setOpen(!open)} aria-label={`Notifications${count ? `, ${count} unread` : ''}`} aria-expanded={open}>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8" /><path d="M10 20a2 2 0 0 0 4 0" /></svg>
        {count > 0 && <span className="dot-count">{count > 9 ? '9+' : count}</span>}
      </button>
      {open && (
        <div className="menu menu-wide" role="menu">
          <div className="menu-head">
            <strong>Notifications</strong>
            <button className="link" onClick={async () => { await post('/notifications/read', {}); refresh() }}>Mark all read</button>
          </div>
          {(data?.items ?? []).filter((n: Json) => n.type !== 'message').map((item: Json) => (
            <button key={item.id} className={`notification ${item.read_at ? '' : 'unread'}`} onClick={() => openItem(item)}>
              <strong>{item.title}</strong>
              <span>{item.body}</span>
              <span className="muted small">{timeAgo(item.created_at)}</span>
            </button>
          ))}
          {data && !data.items.length && <p className="muted pad">Nothing yet. Order and dispute updates show up here.</p>}
          <Link className="menu-foot" to="/notifications" onClick={() => setOpen(false)}>See all notifications</Link>
        </div>
      )}
    </div>
  )
}

function AccountMenu({ onSwitch }: { onSwitch: () => void }) {
  const { user, logout, site } = useSession()
  const [open, setOpen] = useState(false)
  const ref = useOutsideClose(open, () => setOpen(false))
  const navigate = useNavigate()
  const location = useLocation()
  useEffect(() => {
    setOpen(false)
  }, [location.pathname])
  if (!user) return null
  return (
    <div className="menu-anchor" ref={ref}>
      <button className="avatar-button" onClick={() => setOpen(!open)} aria-label="Account menu" aria-expanded={open}>
        <Avatar user={user} size={34} />
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="menu-user">
            <strong>{user.name}</strong>
            <span className="muted small">{user.username ? `@${user.username}` : 'No username yet'}</span>
          </div>
          <Link to={`/u/${user.username || user.wallet_address}`}>Profile</Link>
          <Link to="/dashboard">Dashboard</Link>
          <Link to="/selling">My listings</Link>
          <Link to="/saved">Saved</Link>
          <Link to="/disputes">Disputes</Link>
          <Link to="/jury">Jury duty</Link>
          <Link to="/settings">Settings</Link>
          {site?.demo_mode && <button onClick={() => { setOpen(false); onSwitch() }}>Switch demo account</button>}
          <button onClick={async () => { await logout(); navigate('/') }}>Sign out</button>
        </div>
      )}
    </div>
  )
}

function SearchBox() {
  const navigate = useNavigate()
  const location = useLocation()
  const [text, setText] = useState('')
  useEffect(() => {
    if (location.pathname === '/search') setText(new URLSearchParams(location.search).get('q') ?? '')
  }, [location])
  const submit = (event: FormEvent) => {
    event.preventDefault()
    navigate(`/search${text.trim() ? `?q=${encodeURIComponent(text.trim())}` : ''}`)
  }
  return (
    <form className="search-box" role="search" onSubmit={submit}>
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="What service are you looking for?" aria-label="Search services" />
      <button aria-label="Search">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
      </button>
    </form>
  )
}

function Toasts() {
  const toasts = useToasts()
  const navigate = useNavigate()
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast-${t.kind}`} onClick={() => { if (t.link) navigate(t.link); dismiss(t.id) }} role="status">{t.text}</div>
      ))}
    </div>
  )
}

export default function Layout({ children }: { children: ReactNode }) {
  const { user, ready, site } = useSession()
  const [switching, setSwitching] = useState(false)
  const { data: summary } = useApi(user ? '/me/summary' : null, { refetchInterval: 30_000 })
  const { data: categories } = useApi('/categories')
  useLiveUpdates((notification) => toast(`${notification.title}${notification.body ? `: ${notification.body}` : ''}`, 'info', notification.link))
  const location = useLocation()
  // Braces matter: newer browsers return a Promise from scrollTo, and an effect must return a function or nothing.
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [location.pathname])

  return (
    <div className="app">
      {site?.demo_mode && (
        <div className="demo-bar">
          <span>Demo mode on a local test chain. Accounts, listings and reviews are sample data.</span>
          <button className="link" onClick={() => setSwitching(true)}>{user ? 'Switch account' : 'Pick a demo account'}</button>
        </div>
      )}
      {site?.unreachable && <div className="demo-bar danger">The Pact API is not reachable. Start the backend, then reload.</div>}
      <header className="topbar">
        <div className="topbar-inner">
          <Logo />
          <SearchBox />
          <nav className="topnav" aria-label="Main">
            <NavLink to="/search">Explore</NavLink>
            <ThemeToggle />
            {user ? (
              <>
                <NavLink to="/orders">Orders{summary?.open_orders ? <span className="pill">{summary.open_orders}</span> : null}</NavLink>
                <NavLink to="/inbox">Inbox{summary?.unread_messages ? <span className="pill hot">{summary.unread_messages}</span> : null}</NavLink>
                {summary?.jury_duty ? <NavLink to="/jury">Jury<span className="pill hot">{summary.jury_duty}</span></NavLink> : null}
                <Bell count={summary?.unread_notifications ?? 0} />
                <AccountMenu onSwitch={() => setSwitching(true)} />
              </>
            ) : ready ? (
              <>
                <NavLink to="/courts">How disputes work</NavLink>
                <Link to="/login" className="nav-plain">Sign in</Link>
                <Link to="/login?join=1" className="button small">Join</Link>
              </>
            ) : null}
          </nav>
        </div>
        <div className="catbar">
          <div className="catbar-inner">
            {(categories ?? []).map((c: Json) => (
              <NavLink key={c.slug} to={`/category/${c.slug}`}>{c.name}</NavLink>
            ))}
          </div>
        </div>
      </header>
      <main className="page">{children}</main>
      <footer className="footer">
        <div className="footer-inner">
          <div><Logo /><p className="muted small">Freelance work with every milestone held in escrow and disputes settled by staked jurors.</p></div>
          <div><h4>Marketplace</h4><Link to="/search">Explore services</Link><Link to="/selling/new">Offer a service</Link><Link to="/orders">Your orders</Link></div>
          <div><h4>Trust</h4><Link to="/courts">Courts and disputes</Link><Link to="/jury">Become a juror</Link><Link to="/disputes">Your disputes</Link></div>
          <div><h4>Account</h4><Link to="/settings">Settings</Link><Link to="/inbox">Inbox</Link><Link to="/dashboard">Dashboard</Link></div>
        </div>
      </footer>
      {switching && <DemoSwitcher onClose={() => setSwitching(false)} />}
      <Toasts />
    </div>
  )
}
