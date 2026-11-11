import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { DemoAccountList } from '../components/DemoAccounts'
import { Logo } from '../components/Layout'
import { Avatar, Field } from '../components/ui'
import { patch, post, uploadFile, type Json } from '../lib/api'
import { shortAddress } from '../lib/format'
import { useSession } from '../lib/session'
import { toast } from '../lib/toast'
import { readable } from '../lib/wallet'

export function LoginPage() {
  const { user, site, loginWithPassword, loginWithWallet } = useSession()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const joining = params.get('join') === '1'
  const next = params.get('next') || '/'
  const [identifier, setIdentifier] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const done = (me: Json) => navigate(me.onboarded ? next : '/settings?welcome=1', { replace: true })
  const attempt = async (action: () => Promise<Json>) => {
    setBusy(true)
    setError(null)
    try {
      done(await action())
    } catch (caught) {
      setError(readable(caught))
    } finally {
      setBusy(false)
    }
  }
  if (user) return <div className="container narrow"><h1>You are signed in as {user.name}</h1><p><Link to="/">Go to the marketplace</Link></p></div>
  return (
    <div className="container login">
      <div className="login-card">
        <Logo />
        <h1>{joining ? 'Join Pact' : 'Sign in to Pact'}</h1>
        <p className="muted">{joining
          ? 'Your wallet is your account: it pays into escrow and receives payouts. Connect it, then pick a username and, if you like, a password for quicker sign-ins.'
          : 'Use your wallet, or the username and password you set in your account settings.'}</p>
        <button className="button block" disabled={busy} onClick={() => attempt(loginWithWallet)}>{busy ? 'Waiting for your wallet…' : 'Continue with wallet'}</button>
        {!joining && (
          <>
            <div className="divider"><span>or</span></div>
            <form className="stack" onSubmit={(event: FormEvent) => { event.preventDefault(); attempt(() => loginWithPassword(identifier, password)) }}>
              <Field label="Username or email"><input value={identifier} onChange={(e) => setIdentifier(e.target.value)} autoComplete="username" required /></Field>
              <Field label="Password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></Field>
              <button className="button ghost block" disabled={busy}>Sign in</button>
            </form>
          </>
        )}
        {error && <div className="note note-error" role="alert">{error}</div>}
        <p className="muted small center">{joining ? <>Already have an account? <Link to="/login">Sign in</Link></> : <>New here? <Link to="/login?join=1">Create an account</Link></>}</p>
      </div>
      {site?.demo_mode && (
        <div className="login-demo">
          <h2>Or explore with a demo account</h2>
          <p className="muted">One click, no wallet needed. Open a second browser profile or a private window to play the other side of an order.</p>
          <DemoAccountList onDone={() => navigate(next, { replace: true })} />
        </div>
      )}
    </div>
  )
}

const LEVELS = ['Basic', 'Conversational', 'Fluent', 'Native']

export function SettingsPage() {
  const { user, reload } = useSession()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const welcome = params.get('welcome') === '1' || !user.onboarded
  const [form, setForm] = useState({
    display_name: user.display_name ?? '', username: user.username ?? '', email: user.email ?? '',
    headline: user.headline ?? '', bio: user.bio ?? '', country: user.country ?? '', website: user.website ?? '',
    skills: (user.skills ?? []).join(', '),
  })
  const [languages, setLanguages] = useState<Json[]>(user.languages ?? [])
  const [avatar, setAvatar] = useState<string | null>(user.avatar_cid)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [passwords, setPasswords] = useState({ current: '', next: '' })
  const set = (key: keyof typeof form) => (event: { target: { value: string } }) => setForm({ ...form, [key]: event.target.value })

  const save = async (event: FormEvent) => {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      await patch('/users/me', {
        display_name: form.display_name.trim() || null, username: form.username.trim() || null,
        email: form.email.trim() || null, headline: form.headline.trim() || null, bio: form.bio.trim() || null,
        country: form.country.trim() || null, website: form.website.trim() || null, avatar_cid: avatar,
        skills: form.skills.split(',').map((s: string) => s.trim()).filter(Boolean),
        languages: languages.filter((l) => l.language.trim()),
      })
      await reload()
      toast('Profile saved')
      if (welcome && form.username.trim()) navigate('/')
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setSaving(false)
    }
  }
  const changePassword = async (event: FormEvent) => {
    event.preventDefault()
    try {
      await post('/auth/password', { current_password: passwords.current || null, new_password: passwords.next })
      setPasswords({ current: '', next: '' })
      await reload()
      toast('Password saved. You can now sign in with your username or email.')
    } catch (caught) {
      toast((caught as Error).message, 'error')
    }
  }
  return (
    <div className="container narrow">
      <h1>{welcome ? 'Welcome to Pact' : 'Settings'}</h1>
      {welcome && <p className="note">Pick a username to finish setting up. It is how clients and contractors find you; everything else is optional.</p>}
      <form className="card stack" onSubmit={save}>
        <h2>Profile</h2>
        <div className="row gap">
          <Avatar user={{ ...user, avatar_cid: avatar }} size={64} />
          <label className="button ghost small">Upload photo
            <input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={async (e) => {
              const file = e.target.files?.[0]
              if (!file) return
              try { setAvatar((await uploadFile(file)).cid) } catch (caught) { toast((caught as Error).message, 'error') }
            }} />
          </label>
          {avatar && <button type="button" className="link" onClick={() => setAvatar(null)}>Remove</button>}
        </div>
        <div className="grid-2">
          <Field label="Username" hint="3-50 letters, digits, _ . or -"><input value={form.username} onChange={set('username')} required={welcome} /></Field>
          <Field label="Display name"><input value={form.display_name} onChange={set('display_name')} maxLength={80} /></Field>
          <Field label="Email" hint="Only you can see it. Used for password sign-in."><input type="email" value={form.email} onChange={set('email')} /></Field>
          <Field label="Country"><input value={form.country} onChange={set('country')} maxLength={60} /></Field>
        </div>
        <Field label="Headline" hint="One line under your name, e.g. “Brand identity designer”"><input value={form.headline} onChange={set('headline')} maxLength={140} /></Field>
        <Field label="About you"><textarea rows={4} value={form.bio} onChange={set('bio')} maxLength={5000} /></Field>
        <Field label="Skills" hint="Comma-separated"><input value={form.skills} onChange={set('skills')} /></Field>
        <Field label="Website"><input value={form.website} onChange={set('website')} placeholder="https://" /></Field>
        <div className="field"><span className="field-label">Languages</span>
          {languages.map((language, index) => (
            <div className="row gap" key={index}>
              <input aria-label="Language" value={language.language} placeholder="Language" onChange={(e) => setLanguages(languages.map((l, i) => (i === index ? { ...l, language: e.target.value } : l)))} />
              <select aria-label="Level" value={language.level} onChange={(e) => setLanguages(languages.map((l, i) => (i === index ? { ...l, level: e.target.value } : l)))}>{LEVELS.map((l) => <option key={l}>{l}</option>)}</select>
              <button type="button" className="icon-button" aria-label="Remove language" onClick={() => setLanguages(languages.filter((_, i) => i !== index))}>✕</button>
            </div>
          ))}
          <button type="button" className="link" onClick={() => setLanguages([...languages, { language: '', level: 'Fluent' }])}>+ Add a language</button>
        </div>
        {error && <div className="note note-error" role="alert">{error}</div>}
        <div className="actions"><button className="button" disabled={saving}>{saving ? 'Saving…' : 'Save profile'}</button></div>
      </form>

      <form className="card stack" onSubmit={changePassword}>
        <h2>Password sign-in</h2>
        <p className="muted">{user.has_password ? 'Change the password you use with your username or email.' : 'Optional: set a password to sign in with your username or email instead of signing a wallet message each time. Payments always need your wallet.'}</p>
        {user.has_password && <Field label="Current password"><input type="password" value={passwords.current} onChange={(e) => setPasswords({ ...passwords, current: e.target.value })} autoComplete="current-password" /></Field>}
        <Field label="New password" hint="At least 8 characters"><input type="password" minLength={8} required value={passwords.next} onChange={(e) => setPasswords({ ...passwords, next: e.target.value })} autoComplete="new-password" /></Field>
        <div className="actions"><button className="button ghost">{user.has_password ? 'Change password' : 'Set password'}</button></div>
      </form>

      <div className="card">
        <h2>Wallet</h2>
        <p>Your account is the wallet <code title={user.wallet_address}>{shortAddress(user.wallet_address)}</code>. It funds milestones, receives payouts and signs jury votes. {user.is_demo && 'This is a demo account on the local chain, so the app signs for it.'}</p>
      </div>
    </div>
  )
}
