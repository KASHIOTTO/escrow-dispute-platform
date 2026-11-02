import type { Address, Hex } from 'viem'
import { createSiweMessage } from 'viem/siwe'
import { env } from '../config/env'

/**
 * Sign-In with Ethereum against the FastAPI backend:
 * GET /api/v1/auth/nonce -> wallet signs an EIP-4361 message -> POST /api/v1/auth/verify -> JWT (Bearer token).
 * The session lives in memory and in sessionStorage (per tab), keyed to the wallet and chain it was issued for.
 */
export interface Session {
  token: string
  address: string
  chainId: number
  expiresAt: number // epoch ms
}

type SignMessage = (args: { message: string }) => Promise<Hex>

const STORAGE_KEY = 'escrow.session'
const RENEW_BEFORE_MS = 60_000
let current: Session | null = null

function read(): Session | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    return raw ? (JSON.parse(raw) as Session) : null
  } catch {
    return null
  }
}

function write(session: Session | null) {
  try {
    if (session) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session))
    else sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // storage unavailable (private mode): the in-memory session still works for this page
  }
}

async function errorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
  } catch {
    // fall through
  }
  return `HTTP ${response.status}`
}

export async function signIn(address: Address, chainId: number, signMessage: SignMessage): Promise<Session> {
  const nonceResponse = await fetch(`${env.apiUrl}/api/v1/auth/nonce`)
  if (!nonceResponse.ok) throw new Error(`Sign-in failed: ${await errorDetail(nonceResponse)}`)
  const { nonce } = (await nonceResponse.json()) as { nonce: string }

  const message = createSiweMessage({
    domain: window.location.host,
    address,
    statement: 'Sign in to Milestone Escrow',
    uri: window.location.origin,
    version: '1',
    chainId,
    nonce,
  })
  const signature = await signMessage({ message })

  const verifyResponse = await fetch(`${env.apiUrl}/api/v1/auth/verify`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ message, signature }),
  })
  if (!verifyResponse.ok) throw new Error(await errorDetail(verifyResponse))
  const body = (await verifyResponse.json()) as { access_token: string; address: string; expires_at: string }
  current = { token: body.access_token, address: body.address, chainId, expiresAt: Date.parse(body.expires_at) }
  write(current)
  return current
}

/** Returns a valid bearer token for this wallet and chain, signing in (one wallet signature) when needed. */
export async function ensureSession(address: Address, chainId: number, signMessage: SignMessage): Promise<string> {
  const session = current ?? read()
  if (
    session &&
    session.address.toLowerCase() === address.toLowerCase() &&
    session.chainId === chainId &&
    session.expiresAt - Date.now() > RENEW_BEFORE_MS
  ) {
    current = session
    return session.token
  }
  return (await signIn(address, chainId, signMessage)).token
}

export function clearSession() {
  current = null
  write(null)
}

export const authHeaders = (token: string): Record<string, string> => ({ Authorization: `Bearer ${token}` })