import type { Address, Hex } from 'viem'
import { readContract } from 'wagmi/actions'
import { jurorCourtAbi } from '../abis/JurorCourt'
import { juryTokenAbi } from '../abis/JuryToken'
import { milestoneEscrowAbi } from '../abis/MilestoneEscrow'
import { config } from '../config/wagmi'
import { activeChainId } from './wallet'

export { jurorCourtAbi, juryTokenAbi, milestoneEscrowAbi }

/** Draws and settlements loop over jurors, so wallets' gas estimates can come up short: give these a fixed budget. */
export const DISPUTE_GAS = 3_000_000n

const BASE58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'

/** CIDv0 ("Qm...") to the 32-byte sha-256 digest the escrow contract stores. */
export function cidToBytes32(cid: string): Hex {
  let value = 0n
  for (const char of cid) {
    const digit = BASE58.indexOf(char)
    if (digit < 0) throw new Error('Not a CIDv0')
    value = value * 58n + BigInt(digit)
  }
  const hex = value.toString(16).padStart(68, '0')
  if (!hex.startsWith('1220') || hex.length !== 68) throw new Error('Only CIDv0 (sha2-256) files can be anchored on-chain')
  return `0x${hex.slice(4)}`
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const read = (parameters: any) => readContract(config, { ...parameters, chainId: activeChainId() }) as Promise<any>

export const arbitrationCost = (court: string): Promise<bigint> =>
  read({ address: court as Address, abi: jurorCourtAbi, functionName: 'arbitrationCost', args: ['0x'] })

export const appealCost = (court: string, disputeId: number): Promise<bigint> =>
  read({ address: court as Address, abi: jurorCourtAbi, functionName: 'getAppealCost', args: [BigInt(disputeId)] })

export const hashVote = (court: string, disputeId: number, round: number, juror: string, ruling: number, salt: Hex): Promise<Hex> =>
  read({ address: court as Address, abi: jurorCourtAbi, functionName: 'hashVote', args: [BigInt(disputeId), BigInt(round), juror as Address, BigInt(ruling), salt] })

export async function jurorPosition(court: string, juror: string) {
  const [staked, rewards, active] = await Promise.all([
    read({ address: court as Address, abi: jurorCourtAbi, functionName: 'stakedBalance', args: [juror as Address] }),
    read({ address: court as Address, abi: jurorCourtAbi, functionName: 'ethRewards', args: [juror as Address] }),
    read({ address: court as Address, abi: jurorCourtAbi, functionName: 'activeDisputeCount', args: [juror as Address] }),
  ])
  return { staked: staked as bigint, rewards: rewards as bigint, active: Number(active) }
}

export async function tokenPosition(token: string, holder: string) {
  const [balance, claimed] = await Promise.all([
    read({ address: token as Address, abi: juryTokenAbi, functionName: 'balanceOf', args: [holder as Address] }),
    read({ address: token as Address, abi: juryTokenAbi, functionName: 'faucetClaimed', args: [holder as Address] }),
  ])
  return { balance: balance as bigint, faucetClaimed: claimed as boolean }
}

export const pendingWithdrawal = (escrow: string, who: string): Promise<bigint> =>
  read({ address: escrow as Address, abi: milestoneEscrowAbi, functionName: 'pendingWithdrawals', args: [who as Address] })
