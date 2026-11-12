import { createConfig, http } from 'wagmi'
import { arbitrumSepolia, foundry } from 'wagmi/chains'
import { injected, mock } from 'wagmi/connectors'
import { ANVIL_ACCOUNTS, env } from './env'

/**
 * Two ways to sign:
 *  - `injected`: MetaMask or any browser wallet (real users).
 *  - `mock` ("Local dev wallets"): forwards signing to the local Anvil node, which holds the keys of its public
 *    development accounts. It only works against a local chain; it is what the demo sign-in and Playwright use.
 */
export const devWallet = mock({ accounts: [ANVIL_ACCOUNTS[0], ...ANVIL_ACCOUNTS.slice(1)] })

export const config = createConfig({
  chains: [foundry, arbitrumSepolia],
  connectors: [injected(), devWallet],
  // Plain eth_call per read: no dependency on a Multicall3 contract being deployed on the chain.
  batch: { multicall: false },
  pollingInterval: 1_000,
  transports: {
    [foundry.id]: http(env.rpcUrl),
    [arbitrumSepolia.id]: http(import.meta.env.VITE_RPC_URL_ARBITRUM_SEPOLIA || undefined),
  },
})

declare module 'wagmi' {
  interface Register {
    config: typeof config
  }
}
