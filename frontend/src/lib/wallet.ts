import type { Abi, Address, Hex, TransactionReceipt } from 'viem'
import { createSiweMessage } from 'viem/siwe'
import { connect, getConnections, getPublicClient, signMessage, switchChain, waitForTransactionReceipt, writeContract } from 'wagmi/actions'
import { config } from '../config/wagmi'
import { isDevWallet } from '../config/env'
import { api, get, writeSession, type Json } from './api'

export const LOCAL_CHAIN_ID = 31337
let chainId = LOCAL_CHAIN_ID
export const setChainId = (id: number) => {
  chainId = id
}
export const activeChainId = () => chainId

/** Local dev wallets are signed for by the Anvil node; everything else goes through the browser wallet. */
export const usesDevWallet = (address: string) => chainId === LOCAL_CHAIN_ID && isDevWallet(address)

async function connectorFor(address: string) {
  const dev = usesDevWallet(address)
  const type = dev ? 'mock' : 'injected'
  const existing = getConnections(config).find((c) => c.connector.type === type)
  if (existing && existing.accounts.some((a) => a.toLowerCase() === address.toLowerCase())) return existing.connector
  const connector = config.connectors.find((c) => c.type === type)
  if (!connector) throw new Error('No wallet connector available')
  if (!dev && typeof (window as { ethereum?: unknown }).ethereum === 'undefined')
    throw new Error('No browser wallet found. Install MetaMask, or use a demo account on the local chain.')
  let accounts: readonly Address[]
  try {
    accounts = existing ? existing.accounts : (await connect(config, { connector, chainId: chainId as 31337 })).accounts
  } catch (error) {
    if (!/already connected/i.test(String(error))) throw error
    accounts = getConnections(config).find((c) => c.connector.type === type)?.accounts ?? []
  }
  if (!accounts.some((a) => a.toLowerCase() === address.toLowerCase()))
    throw new Error(`Your wallet is on a different account. Switch it to ${address.slice(0, 6)}…${address.slice(-4)} and try again.`)
  return connector
}

/** Ask the browser wallet for its account (used by "Continue with wallet"). */
export async function connectInjected(): Promise<Address> {
  if (typeof (window as { ethereum?: unknown }).ethereum === 'undefined')
    throw new Error('No browser wallet found. Install MetaMask to continue with a wallet.')
  const connector = config.connectors.find((c) => c.type === 'injected')!
  const existing = getConnections(config).find((c) => c.connector.type === 'injected')
  const accounts = existing ? existing.accounts : (await connect(config, { connector })).accounts
  return accounts[0]
}

/** Sign-In with Ethereum: nonce, EIP-4361 message signed by the wallet, JWT back. */
export async function signInWithWallet(address: Address): Promise<Json> {
  const connector = await connectorFor(address)
  const { nonce } = await get('/auth/nonce')
  const message = createSiweMessage({
    domain: window.location.host, address, statement: 'Sign in to Pact', uri: window.location.origin,
    version: '1', chainId, nonce,
  })
  const signature = await signMessage(config, { account: address, message, connector })
  const session = await api('/auth/verify', { method: 'POST', body: { message, signature } })
  writeSession({ token: session.access_token, address: session.address, expiresAt: Date.parse(session.expires_at) })
  return session
}

export interface TxRequest {
  address: Address
  abi: Abi | readonly unknown[]
  functionName: string
  args?: readonly unknown[]
  value?: bigint
  /**
   * Juror draws and payouts loop over jurors and depend on the block they land in, so the wallet's estimate can
   * come up short. With padGas the estimate is doubled.
   */
  padGas?: boolean
}

/** Send a transaction as `from` and wait until it is mined. Throws with the revert reason when it fails. */
export async function sendTx(from: string, request: TxRequest): Promise<TransactionReceipt> {
  const connector = await connectorFor(from)
  if (!usesDevWallet(from)) await switchChain(config, { chainId: chainId as 31337, connector }).catch(() => undefined)
  let hash: Hex
  try {
    const { padGas, ...call } = request
    let gas: bigint | undefined
    if (padGas) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const estimate = await getPublicClient(config, { chainId: chainId as 31337 })!.estimateContractGas({ ...(call as any), account: from as Address })
      gas = estimate * 2n
    }
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    hash = await writeContract(config, { ...(call as any), gas, account: from as Address, connector, chainId: chainId as 31337 })
  } catch (error) {
    throw new Error(readable(error))
  }
  const receipt = await waitForTransactionReceipt(config, { hash, chainId: chainId as 31337 })
  if (receipt.status !== 'success') throw new Error('The transaction was mined but reverted.')
  return receipt
}

export function readable(error: unknown): string {
  const e = error as { shortMessage?: string; details?: string; message?: string; cause?: { reason?: string; shortMessage?: string } }
  const text = e?.cause?.reason || e?.shortMessage || e?.cause?.shortMessage || e?.details || e?.message || String(error)
  if (/user rejected|denied/i.test(text)) return 'You rejected the request in your wallet.'
  const reason = /reverted with the following reason:\s*(.+)/i.exec(text)
  return (reason ? reason[1] : text).split('\n')[0]
}

/** Wait until the backend has mirrored the block a transaction was mined in, so the next fetch shows its effect. */
export async function waitForIndexer(blockNumber: bigint, timeoutMs = 20_000): Promise<void> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    try {
      const status = await get('/chain/status')
      if (status.indexed_block !== null && BigInt(status.indexed_block) >= blockNumber) return
    } catch {
      /* keep waiting */
    }
    await new Promise((resolve) => setTimeout(resolve, 400))
  }
}
