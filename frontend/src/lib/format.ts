import { formatEther, parseEther } from 'viem'

export function eth(wei: string | bigint | number | null | undefined, digits = 4): string {
  if (wei === null || wei === undefined || wei === '') return '0'
  const value = Number(formatEther(BigInt(wei)))
  return value.toLocaleString('en-US', { maximumFractionDigits: digits })
}

export const ethLabel = (wei: string | bigint | number | null | undefined) => `${eth(wei)} ETH`

export function toWei(amount: string): string | null {
  try {
    const value = parseEther(amount.trim() as `${number}`)
    return value > 0n ? value.toString() : null
  } catch {
    return null
  }
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return ''
  const seconds = Math.round((Date.now() - Date.parse(iso)) / 1000)
  if (seconds < 45) return 'just now'
  const units: [number, string][] = [[60, 'minute'], [3600, 'hour'], [86400, 'day'], [2592000, 'month'], [31536000, 'year']]
  let label = ''
  for (const [size, name] of units) {
    if (seconds >= size) {
      const count = Math.floor(seconds / size)
      label = `${count} ${name}${count === 1 ? '' : 's'} ago`
    }
  }
  return label || 'a minute ago'
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

/** "2d 4h", "3m 12s", or "" once the moment has passed. */
export function countdown(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ''
  let seconds = Math.floor((Date.parse(iso) - now) / 1000)
  if (seconds <= 0) return ''
  const days = Math.floor(seconds / 86400)
  seconds -= days * 86400
  const hours = Math.floor(seconds / 3600)
  seconds -= hours * 3600
  const minutes = Math.floor(seconds / 60)
  seconds -= minutes * 60
  if (days) return `${days}d ${hours}h`
  if (hours) return `${hours}h ${minutes}m`
  return `${minutes}m ${String(seconds).padStart(2, '0')}s`
}

export const shortAddress = (address: string | null | undefined) =>
  address ? `${address.slice(0, 6)}…${address.slice(-4)}` : ''

export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

export function fileSize(bytes: number | null | undefined): string {
  if (!bytes) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export const STATE_LABELS: Record<string, string> = {
  REQUESTED: 'Requested', OFFERED: 'Offer sent', ACCEPTED: 'Awaiting funding', ACTIVE: 'In progress',
  IN_DISPUTE: 'In dispute', COMPLETED: 'Completed', DECLINED: 'Declined', CANCELLED: 'Cancelled',
  PROPOSED: 'Proposed', AGREED: 'Awaiting funding', WITHDRAWN: 'Withdrawn', DEPOSITED: 'In progress',
  SUBMITTED: 'Delivered', APPROVED: 'Approved', REFUNDED: 'Refunded', DISPUTED: 'In dispute',
  RESOLVED: 'Resolved by jury', WAITING: 'Drawing jury', COMMIT: 'Jurors voting', REVEAL: 'Votes being revealed',
  APPEAL: 'Appeal window', EXECUTION: 'Finalising', PAUSED: 'Paused',
}
export const stateLabel = (state: string) => STATE_LABELS[state] ?? state

export const RULINGS: Record<number, string> = { 1: 'Refund the client', 2: 'Pay the contractor', 3: 'Split the payment' }
