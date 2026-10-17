import { bytesToHex, hexToBytes, type Hex } from 'viem'

// Mirror of backend/app/core/cid.py. MilestoneEscrow stores the 32-byte sha2-256 digest of a CIDv0
// ("Qm...") as bytes32; the 0x1220 multihash prefix is stripped on submit and restored on read.
const ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'

export function base58Encode(bytes: Uint8Array): string {
  let value = 0n
  for (const byte of bytes) value = (value << 8n) | BigInt(byte)
  let encoded = ''
  while (value > 0n) {
    encoded = ALPHABET[Number(value % 58n)] + encoded
    value /= 58n
  }
  let leadingZeros = 0
  while (leadingZeros < bytes.length && bytes[leadingZeros] === 0) leadingZeros++
  return '1'.repeat(leadingZeros) + encoded
}

export function base58Decode(input: string): Uint8Array {
  let value = 0n
  for (const char of input) {
    const digit = ALPHABET.indexOf(char)
    if (digit < 0) throw new Error(`Invalid base58 character "${char}"`)
    value = value * 58n + BigInt(digit)
  }
  const body: number[] = []
  while (value > 0n) {
    body.unshift(Number(value & 0xffn))
    value >>= 8n
  }
  let leadingOnes = 0
  while (leadingOnes < input.length && input[leadingOnes] === '1') leadingOnes++
  return Uint8Array.from([...new Array<number>(leadingOnes).fill(0), ...body])
}

export function cidV0ToBytes32(cid: string): Hex {
  const raw = base58Decode(cid.trim())
  if (raw.length !== 34 || raw[0] !== 0x12 || raw[1] !== 0x20) {
    throw new Error('Only CIDv0 ("Qm…", sha2-256) CIDs can be recorded on-chain')
  }
  return bytesToHex(raw.slice(2))
}

export function bytes32ToCidV0(digest: Hex): string {
  const bytes = hexToBytes(digest)
  if (bytes.length !== 32) throw new Error('Expected a 32-byte digest')
  return base58Encode(Uint8Array.from([0x12, 0x20, ...bytes]))
}
