/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string
  readonly VITE_CHAIN?: 'anvil' | 'arbitrumSepolia'
  readonly VITE_RPC_URL_ANVIL?: string
  readonly VITE_RPC_URL_ARBITRUM_SEPOLIA?: string
  readonly VITE_CONTRACT_ADDRESS?: string
  readonly VITE_ARBITRATOR_ADDRESS?: string
  readonly VITE_IPFS_GATEWAY_URL?: string
  readonly VITE_E2E?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
