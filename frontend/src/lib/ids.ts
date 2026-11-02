// Mirror of backend/app/core/ids.py: deterministic UUIDv5s for on-chain agreements/milestones, so the
// REST API (keyed by UUID) can be called with ids derived from the contract's uint256 counters.
const ESCROW_ID_NAMESPACE = '8f0c3d9e-2b7a-4c1e-9a55-6f3e1d2c4b70'

async function uuidV5(name: string, namespace: string = ESCROW_ID_NAMESPACE): Promise<string> {
  if (!globalThis.crypto?.subtle) {
    throw new Error('Web Crypto is unavailable; serve the app from https:// or http://localhost')
  }
  const nsHex = namespace.replace(/-/g, '')
  const nsBytes = Uint8Array.from(nsHex.match(/../g)!.map((byte) => parseInt(byte, 16)))
  const nameBytes = new TextEncoder().encode(name)
  const input = new Uint8Array(nsBytes.length + nameBytes.length)
  input.set(nsBytes)
  input.set(nameBytes, nsBytes.length)

  const hash = new Uint8Array(await crypto.subtle.digest('SHA-1', input)).slice(0, 16)
  hash[6] = (hash[6] & 0x0f) | 0x50 // version 5
  hash[8] = (hash[8] & 0x3f) | 0x80 // RFC 4122 variant
  const hex = Array.from(hash, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export const agreementUuid = (chainId: number, escrowAddress: string, agreementId: bigint) =>
  uuidV5(`${chainId}:${escrowAddress.toLowerCase()}:agreement:${agreementId}`)

export const milestoneUuid = (chainId: number, escrowAddress: string, agreementId: bigint, milestoneIndex: bigint) =>
  uuidV5(`${chainId}:${escrowAddress.toLowerCase()}:milestone:${agreementId}:${milestoneIndex}`)

export const disputeUuid = (chainId: number, arbitratorAddress: string, arbitratorDisputeId: bigint) =>
  uuidV5(`${chainId}:${arbitratorAddress.toLowerCase()}:dispute:${arbitratorDisputeId}`)