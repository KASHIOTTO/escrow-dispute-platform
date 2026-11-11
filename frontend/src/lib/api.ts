import { env } from '../config/env'

/** API payloads are plain JSON documented at <api>/docs; pages read the fields they need. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = any

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
  }
}

const TOKEN_KEY = 'pact.session'
export interface StoredSession {
  token: string
  address: string
  expiresAt: number
}

export function readSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem(TOKEN_KEY)
    const session = raw ? (JSON.parse(raw) as StoredSession) : null
    return session && session.expiresAt > Date.now() + 30_000 ? session : null
  } catch {
    return null
  }
}

export function writeSession(session: StoredSession | null) {
  try {
    if (session) localStorage.setItem(TOKEN_KEY, JSON.stringify(session))
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* private mode: the session lasts for this page only */
  }
  window.dispatchEvent(new Event('pact:session'))
}

function detail(body: Json, status: number): string {
  if (typeof body?.detail === 'string') return body.detail
  if (Array.isArray(body?.detail))
    return body.detail
      .map((d: Json) => `${(d.loc ?? []).filter((p: string) => p !== 'body').join('.')}: ${d.msg}`.replace(/^: /, ''))
      .join('; ')
  return `Request failed (${status})`
}

export async function api<T = Json>(path: string, init: { method?: string; body?: unknown; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const session = readSession()
  if (session) headers.Authorization = `Bearer ${session.token}`
  let body: BodyInit | undefined
  if (init.form) body = init.form
  else if (init.body !== undefined) {
    headers['content-type'] = 'application/json'
    body = JSON.stringify(init.body)
  }
  let response: Response
  try {
    response = await fetch(`${env.apiUrl}/api/v1${path}`, { method: init.method ?? (body ? 'POST' : 'GET'), headers, body })
  } catch {
    throw new ApiError(0, `Cannot reach the Pact API at ${env.apiUrl}. Is the backend running?`)
  }
  if (response.status === 204) return undefined as T
  const payload = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && session) writeSession(null)
    throw new ApiError(response.status, detail(payload, response.status))
  }
  return payload as T
}

export const get = <T = Json>(path: string) => api<T>(path)
export const post = <T = Json>(path: string, body: unknown = {}) => api<T>(path, { method: 'POST', body })
export const put = <T = Json>(path: string, body: unknown = {}) => api<T>(path, { method: 'PUT', body })
export const patch = <T = Json>(path: string, body: unknown) => api<T>(path, { method: 'PATCH', body })
export const del = <T = Json>(path: string) => api<T>(path, { method: 'DELETE' })

/** Pin a file through the backend and get its CID back. */
export async function uploadFile(file: File): Promise<{ cid: string; filename: string | null; content_type: string | null; size_bytes: number | null }> {
  const form = new FormData()
  form.append('file', file)
  return api('/ipfs/upload', { form })
}

export const fileUrl = (cid: string | null | undefined) => (cid ? `${env.apiUrl}/api/v1/ipfs/${cid}` : '')
export const wsUrl = (token: string) => `${env.apiUrl.replace(/^http/, 'ws')}/api/v1/ws?token=${encodeURIComponent(token)}`
