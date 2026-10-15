import { createConfig, http, type CreateConnectorFn } from 'wagmi'
import { arbitrumSepolia, foundry } from 'wagmi/chains'
import { injected, mock } from 'wagmi/connectors'
import { ANVIL_ACCOUNTS, env } from './env'

const connectors: CreateConnectorFn[] = [injected()]

if (import.meta.env.VITE_E2E === 'true') {
  // Playwright cannot drive a browser-extension wallet. Only builds made with VITE_E2E=true register wagmi's
  // mock connector, bound to an unlocked Anvil account; `?account=N` picks the persona per browser context.
  // Vite inlines VITE_E2E at build time (set VITE_E2E=false in .env), letting the bundler drop this branch.
  const index = Number(new URLSearchParams(window.location.search).get('account') ?? '0')
  connectors.unshift(mock({ accounts: [ANVIL_ACCOUNTS[index] ?? ANVIL_ACCOUNTS[0]] }))
}

export const config = createConfig({
  // The escrow chain goes first so connectors default to it.
  chains: env.chain.id === arbitrumSepolia.id ? [arbitrumSepolia, foundry] : [foundry, arbitrumSepolia],
  connectors,
  transports: {
    [foundry.id]: http(import.meta.env.VITE_RPC_URL_ANVIL || undefined),
    [arbitrumSepolia.id]: http(import.meta.env.VITE_RPC_URL_ARBITRUM_SEPOLIA || undefined),
  },
})

declare module 'wagmi' {
  interface Register {
    config: typeof config
  }
}
