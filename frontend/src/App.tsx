import { useAccount, useConnect, useDisconnect, useSwitchChain } from 'wagmi'
import { ClientReviewPayoutUI } from './components/ClientReviewPayoutUI'
import { ContractorSubmissionInterface } from './components/ContractorSubmissionInterface'
import { EmployerAgreementInterface } from './components/EmployerAgreementInterface'
import { env } from './config/env'

function WalletBar() {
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

export default function App() {
  return (
    <main className="app">
      <header className="app__header">
        <div>
          <h1>Milestone Escrow</h1>
          <p className="muted">
            {env.chain.name} · contract <code>{env.escrowAddress}</code>
          </p>
        </div>
        <WalletBar />
      </header>

      {env.configErrors.length > 0 ? (
        <div className="status status--error" role="alert">
          <p>Fix the frontend configuration (.env) before continuing:</p>
          <ul>
            {env.configErrors.map((message) => (
              <li key={message}>{message}</li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="panels">
          <EmployerAgreementInterface />
          <ContractorSubmissionInterface />
          <ClientReviewPayoutUI />
        </div>
      )}
    </main>
  )
}
