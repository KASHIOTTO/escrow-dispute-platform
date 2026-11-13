import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Component, StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { WagmiProvider } from 'wagmi'
import App from './App'
import { config } from './config/wagmi'
import { SessionProvider } from './lib/session'
import './index.css'

/** Shows what went wrong instead of a blank page, with a way out if this browser's stored data is the cause. */
class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  render() {
    if (!this.state.error) return this.props.children
    const reset = () => {
      try {
        localStorage.clear()
      } catch {
        /* nothing stored */
      }
      window.location.href = '/'
    }
    return (
      <div className="container narrow">
        <h1>Something went wrong</h1>
        <p className="muted">The page hit an error. Reloading usually helps; if it keeps happening, reset this browser's Pact data (you will be signed out).</p>
        <pre className="note note-error" style={{ whiteSpace: 'pre-wrap' }}>{this.state.error.message}</pre>
        <p className="actions start">
          <button className="button" onClick={() => window.location.reload()}>Reload</button>
          <button className="button ghost" onClick={reset}>Reset and reload</button>
        </p>
      </div>
    )
  }
}

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 5_000, refetchOnWindowFocus: false } } })

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
    <WagmiProvider config={config}>
      <QueryClientProvider client={queryClient}>
        <SessionProvider>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </SessionProvider>
      </QueryClientProvider>
    </WagmiProvider>
    </ErrorBoundary>
  </StrictMode>,
)
