import { useAccount, useConnect, useDisconnect, useSwitchChain } from "wagmi"
import { env } from "../config/env"

export function WalletBar() {
  const { address, chainId, isConnected } = useAccount()
  const { connectors, connect, isPending, error } = useConnect()
  const { disconnect } = useDisconnect()
  const { switchChain, isPending: isSwitching } = useSwitchChain()

  if (!isConnected) {
    return (
      <div className="wallet">
        {connectors.map((connector) => (
          <button key={connector.uid} type="button" disabled={isPending} onClick={() => connect({ connector })}>
            Connect {connector.name}
          </button>
        ))}
        {error && <span className="field-error">{error.message}</span>}
      </div>
    )
  }

  return (
    <div className="wallet">
      <span>
        Connected: <code data-testid="connected-address">{address}</code>
      </span>
      {chainId !== env.chain.id && (
        <button type="button" disabled={isSwitching} onClick={() => switchChain({ chainId: env.chain.id })}>
          Switch to {env.chain.name}
        </button>
      )}
      <button type="button" className="secondary" onClick={() => disconnect()}>
        Disconnect
      </button>
    </div>
  )
}