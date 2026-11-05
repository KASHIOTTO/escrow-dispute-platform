import { getAddress, isAddress, zeroAddress, type Address } from 'viem'
import { arbitrumSepolia, foundry } from 'wagmi/chains'

/** Anvil's deterministic first deployment from account #0 (see contracts/script/Deploy.s.sol). */
export const ANVIL_DEFAULT_ESCROW_ADDRESS: Address = '0x5FbDB2315678afecb367f032d93F642f64180aa3'
export const ANVIL_DEFAULT_JURY_TOKEN_ADDRESS: Address = '0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512'
export const ANVIL_DEFAULT_COURT_ADDRESS: Address = '0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0'

/** Anvil's default, publicly known dev accounts (#0 client persona, #1 contractor persona in E2E). */
export const ANVIL_ACCOUNTS = [
  '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266',
  '0x70997970C51812dc3A010C7d01b50e0d17dc79C8',
  '0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC',
  '0x90F79bf6EB2c4f870365E785982E1f101E93b906',
  '0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65',
  '0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc',
  '0x976EA74026E726554dB657fA54763abd0C3a0aa9',
  '0x14dC79964da2C08b23698B3D3cc7Ca32193d9955',
  '0x23618e81E3f5cdF7f54C3d65f7FBc0aBf5B21E8f',
  '0xa0Ee7A142d267C1f36714E4a8F75612F20a79720',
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
  juryTokenAddress: readAddress(
    'VITE_JURY_TOKEN_ADDRESS',
    import.meta.env.VITE_JURY_TOKEN_ADDRESS,
    chain.id === foundry.id ? ANVIL_DEFAULT_JURY_TOKEN_ADDRESS : undefined,
  ),
  courtAddress: readAddress(
    'VITE_COURT_ADDRESS',
    import.meta.env.VITE_COURT_ADDRESS,
    chain.id === foundry.id ? ANVIL_DEFAULT_COURT_ADDRESS : undefined,
  ),
  defaultArbitrator: readAddress('VITE_ARBITRATOR_ADDRESS', import.meta.env.VITE_ARBITRATOR_ADDRESS, zeroAddress),
  courtFromBlock: /^\d+$/.test(import.meta.env.VITE_COURT_DEPLOY_BLOCK?.trim() ?? '')
    ? BigInt(import.meta.env.VITE_COURT_DEPLOY_BLOCK.trim())
    : undefined,
  ipfsGatewayUrl: trimSlash(import.meta.env.VITE_IPFS_GATEWAY_URL?.trim() || 'https://gateway.pinata.cloud'),
  e2e: import.meta.env.VITE_E2E === 'true',
  configErrors,
} as const

export const ipfsGatewayLink = (cid: string) => `${env.ipfsGatewayUrl}/ipfs/${cid}`
