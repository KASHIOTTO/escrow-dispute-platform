import { getAddress, isAddress, zeroAddress, type Address } from 'viem'
import { arbitrumSepolia, foundry } from 'wagmi/chains'

/** Anvil's deterministic first deployment from account #0 (see contracts/script/Deploy.s.sol). */
export const ANVIL_DEFAULT_ESCROW_ADDRESS: Address = '0x5FbDB2315678afecb367f032d93F642f64180aa3'

/** Anvil's default, publicly known dev accounts (#0 client persona, #1 contractor persona in E2E). */
export const ANVIL_ACCOUNTS = [
  '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266',
  '0x70997970C51812dc3A010C7d01b50e0d17dc79C8',
  '0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC',
] as const satisfies readonly Address[]

const configErrors: string[] = []

const chain = import.meta.env.VITE_CHAIN === 'arbitrumSepolia' ? arbitrumSepolia : foundry

function readAddress(name: string, raw: string | undefined, fallback?: Address): Address {
  const value = raw?.trim()
  if (value && isAddress(value)) return getAddress(value)
  if (!value && fallback) return fallback
  configErrors.push(value ? `${name} is not a valid address: "${value}"` : `${name} is not set`)
  return zeroAddress
}

const trimSlash = (url: string) => url.replace(/\/+$/, '')

export const env = {
  chain,
  apiUrl: trimSlash(import.meta.env.VITE_API_URL?.trim() || 'http://localhost:8000'),
  escrowAddress: readAddress(
    'VITE_CONTRACT_ADDRESS',
    import.meta.env.VITE_CONTRACT_ADDRESS,
    chain.id === foundry.id ? ANVIL_DEFAULT_ESCROW_ADDRESS : undefined,
  ),
  defaultArbitrator: readAddress('VITE_ARBITRATOR_ADDRESS', import.meta.env.VITE_ARBITRATOR_ADDRESS, zeroAddress),
  ipfsGatewayUrl: trimSlash(import.meta.env.VITE_IPFS_GATEWAY_URL?.trim() || 'https://gateway.pinata.cloud'),
  e2e: import.meta.env.VITE_E2E === 'true',
  configErrors,
} as const

export const ipfsGatewayLink = (cid: string) => `${env.ipfsGatewayUrl}/ipfs/${cid}`
