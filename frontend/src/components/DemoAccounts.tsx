import { useState } from 'react'
import type { Json } from '../lib/api'
import { useApi } from '../lib/hooks'
import { useSession } from '../lib/session'
import { toast } from '../lib/toast'
import { readable } from '../lib/wallet'
import { Avatar, Modal, Spinner } from './ui'

const GROUPS: [string, string, string][] = [
  ['client', 'Clients', 'Buy services, fund milestones, approve or dispute deliveries'],
  ['seller', 'Contractors', 'Publish listings, answer requests, deliver work'],
  ['juror', 'Jurors', 'Staked in every court; vote on disputes they are drawn for'],
]

/** One-click sign-in as a seeded account. The local chain signs for these wallets, so no MetaMask is needed. */
export function DemoAccountList({ onDone }: { onDone?: () => void }) {
  const { loginAs, user } = useSession()
  const { data, isLoading } = useApi('/auth/demo-accounts')
  const [busy, setBusy] = useState<string | null>(null)
  if (isLoading) return <Spinner />
  if (!data?.enabled) return null
  if (!data.accounts.length)
    return <p className="muted">Demo accounts are still being created. This takes about a minute after the first start; refresh shortly.</p>
  const pick = async (account: Json) => {
    setBusy(account.wallet_address)
    try {
      await loginAs(account.wallet_address)
      toast(`Signed in as ${account.name}`)
      onDone?.()
    } catch (error) {
      toast(readable(error), 'error')
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="demo-accounts">
      {GROUPS.map(([role, title, blurb]) => (
        <section key={role}>
          <h3>{title} <span className="muted small">{blurb}</span></h3>
          <div className="demo-grid">
            {data.accounts.filter((a: Json) => a.role === role).map((account: Json) => (
              <button key={account.wallet_address} className="demo-account" disabled={busy !== null}
                aria-current={user?.wallet_address === account.wallet_address}
                onClick={() => pick(account)} data-username={account.username}>
                <Avatar user={account} size={34} />
                <span>
                  <strong>{account.name}</strong>
                  <span className="muted small">{busy === account.wallet_address ? 'Signing in…' : account.headline}</span>
                </span>
              </button>
            ))}
          </div>
        </section>
      ))}
      <p className="muted small">These are fictional accounts on a local test chain. Each can also sign in with its username and the password <code>{data.password}</code>.</p>
    </div>
  )
}

export function DemoSwitcher({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="Switch demo account" onClose={onClose} wide>
      <DemoAccountList onDone={onClose} />
    </Modal>
  )
}
