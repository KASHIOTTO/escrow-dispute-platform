import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Address } from 'viem'
import { disconnect } from 'wagmi/actions'
import { config as wagmiConfig } from '../config/wagmi'
import { api, get, post, readSession, writeSession, type Json } from './api'
import { connectInjected, setChainId, signInWithWallet } from './wallet'

interface SessionValue {
  user: Json | null
  ready: boolean
  site: Json | null
  loginWithPassword: (identifier: string, password: string) => Promise<Json>
  loginWithWallet: () => Promise<Json>
  loginAs: (address: string) => Promise<Json>
  logout: () => Promise<void>
  reload: () => Promise<Json | null>
}

const SessionContext = createContext<SessionValue | null>(null)

export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<Json | null>(null)
  const [ready, setReady] = useState(false)
  const [site, setSite] = useState<Json | null>(null)

  const reload = useCallback(async () => {
    if (!readSession()) {
      setUser(null)
      return null
    }
    try {
      const me = await get('/users/me')
      setUser(me)
      return me
    } catch {
      setUser(null)
      return null
    }
  }, [])

  useEffect(() => {
    get('/config')
      .then((value) => {
        setChainId(value.chain_id)
        setSite(value)
      })
      .catch(() => setSite({ unreachable: true, courts: [], demo_mode: false }))
    reload().finally(() => setReady(true))
    // Another tab signed in or out, or the API rejected the token.
    const sync = () => {
      if (!readSession()) setUser(null)
    }
    window.addEventListener('pact:session', sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener('pact:session', sync)
      window.removeEventListener('storage', sync)
    }
  }, [reload])

  const finish = useCallback(async () => {
    queryClient.clear()
    const me = await reload()
    if (!me) throw new Error('Sign-in failed')
    return me
  }, [queryClient, reload])

  const value = useMemo<SessionValue>(
    () => ({
      user, ready, site, reload,
      loginWithPassword: async (identifier, password) => {
        const session = await post('/auth/login', { identifier, password })
        writeSession({ token: session.access_token, address: session.address, expiresAt: Date.parse(session.expires_at) })
        return finish()
      },
      loginWithWallet: async () => {
        await signInWithWallet(await connectInjected())
        return finish()
      },
      loginAs: async (address) => {
        await signInWithWallet(address as Address)
        return finish()
      },
      logout: async () => {
        await api('/auth/logout', { method: 'POST' }).catch(() => undefined)
        writeSession(null)
        await disconnect(wagmiConfig).catch(() => undefined)
        queryClient.clear()
        setUser(null)
      },
    }),
    [user, ready, site, reload, finish, queryClient],
  )
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext)
  if (!value) throw new Error('useSession outside SessionProvider')
  return value
}
