import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { TransactionReceipt } from 'viem'
import { get, readSession, wsUrl, type Json } from './api'
import { useSession } from './session'
import { toast } from './toast'
import { readable, sendTx, waitForIndexer, type TxRequest } from './wallet'

/**
 * GET a JSON endpoint; `enabled: false` (or a null path) skips it. `background: true` keeps `refetchInterval`
 * polling while the tab is hidden: deadlines (court phases, settlement times) change state without any event.
 */
export function useApi<T = Json>(path: string | null, options: { enabled?: boolean; refetchInterval?: number; background?: boolean } = {}) {
  return useQuery<T>({
    queryKey: ['api', path],
    queryFn: () => get<T>(path!),
    enabled: path !== null && options.enabled !== false,
    refetchInterval: options.refetchInterval,
    refetchIntervalInBackground: options.background ?? false,
    retry: (count, error) => count < 1 && (error as { status?: number }).status === undefined,
  })
}

/** Refetch everything on screen (after a write, or when the server says something changed). */
export function useRefresh() {
  const queryClient = useQueryClient()
  return useCallback(() => queryClient.invalidateQueries(), [queryClient])
}

/**
 * Run an action with a busy flag and error reporting. Actions get `send`, which signs a transaction as the
 * signed-in account, waits for it to be mined and then for the backend to index it.
 */
export function useAction() {
  const { user } = useSession()
  const refresh = useRefresh()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const run = useCallback(
    async (name: string, action: (send: (request: TxRequest) => Promise<TransactionReceipt>) => Promise<string | void>) => {
      setBusy(name)
      setError(null)
      try {
        const send = async (request: TxRequest) => {
          if (!user) throw new Error('Sign in first')
          const receipt = await sendTx(user.wallet_address, request)
          await waitForIndexer(receipt.blockNumber)
          return receipt
        }
        const message = await action(send)
        await refresh()
        if (message) toast(message)
        return true
      } catch (caught) {
        const text = readable(caught)
        setError(text)
        toast(text, 'error')
        await refresh()
        return false
      } finally {
        setBusy(null)
      }
    },
    [user, refresh],
  )
  return { run, busy, error, clearError: () => setError(null) }
}

/** Live updates: any push for this account refreshes the queries on screen. */
export function useLiveUpdates(onNotification?: (notification: Json) => void) {
  const { user } = useSession()
  const refresh = useRefresh()
  const handler = useRef(onNotification)
  handler.current = onNotification
  const address = user?.wallet_address
  useEffect(() => {
    if (!address) return
    let socket: WebSocket | null = null
    let closed = false
    let retry: ReturnType<typeof setTimeout> | undefined
    let pending: ReturnType<typeof setTimeout> | undefined
    const open = () => {
      const session = readSession()
      if (!session || closed) return
      socket = new WebSocket(wsUrl(session.token))
      socket.onmessage = (event) => {
        const message = JSON.parse(event.data)
        if (message.type === 'ready' || message.type === 'error') return
        if (message.type === 'notification') handler.current?.(message.notification)
        clearTimeout(pending) // bursts (one transaction emits several events) collapse into one refetch
        pending = setTimeout(refresh, 250)
      }
      socket.onclose = () => {
        if (!closed) retry = setTimeout(open, 3000)
      }
    }
    open()
    return () => {
      closed = true
      clearTimeout(retry)
      clearTimeout(pending)
      socket?.close()
    }
  }, [address, refresh])
}

/** Re-render every second (countdowns). */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(timer)
  }, [intervalMs])
  return now
}
