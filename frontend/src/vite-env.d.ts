/// <reference types="vite/client" />
interface ImportMetaEnv {
  readonly VITE_API_URL?: string
  readonly VITE_RPC_URL_ANVIL?: string
  readonly VITE_RPC_URL_ARBITRUM_SEPOLIA?: string
}
interface ImportMeta {
  readonly env: ImportMetaEnv
}
