import type { BaseError } from 'viem'

interface TxStatusProps {
  testId: string
  hash?: `0x${string}`
  isPending: boolean
  isConfirming: boolean
  isSuccess: boolean
  error: Error | null
  successMessage: string
}

const shortHash = (hash: string) => `${hash.slice(0, 10)}…${hash.slice(-8)}`

/** One status line for a wallet transaction: signature → mining → confirmed / failed. */
export function TxStatus({ testId, hash, isPending, isConfirming, isSuccess, error, successMessage }: TxStatusProps) {
  let text: string | null = null
  let tone = 'info'
  if (error) {
    text = (error as BaseError).shortMessage ?? error.message
    tone = 'error'
  } else if (isPending) {
    text = 'Confirm the transaction in your wallet…'
  } else if (isConfirming) {
    text = `Waiting for confirmation (${shortHash(hash ?? '')})…`
  } else if (isSuccess) {
    text = successMessage
    tone = 'success'
  }
  if (!text) return null
  return (
    <p className={`status status--${tone}`} data-testid={testId} role={tone === 'error' ? 'alert' : 'status'}>
      {text}
    </p>
  )
}
