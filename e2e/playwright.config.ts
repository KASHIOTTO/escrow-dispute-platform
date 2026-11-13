import { defineConfig, devices } from '@playwright/test'

const ANVIL_RPC_URL = process.env.ANVIL_RPC_URL ?? 'http://127.0.0.1:8545'
const ESCROW_CONTRACT_ADDRESS = process.env.ESCROW_CONTRACT_ADDRESS ?? '0x5FbDB2315678afecb367f032d93F642f64180aa3'
const API_URL = process.env.E2E_API_URL ?? 'http://127.0.0.1:8000'
const APP_URL = process.env.E2E_APP_URL ?? 'http://127.0.0.1:5173'
const PYTHON = process.env.PYTHON ?? 'python'
// A dedicated database, reset on every run (the dev database is never touched). Needs a running PostgreSQL:
// `docker compose up -d db` locally; a service container in CI.
const DATABASE_URL =
  process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://escrow_user:escrow_pass@127.0.0.1:5432/escrow_e2e'
// Locally, reuse an already running stack (docker compose up, or the dev servers); CI always boots fresh.
const reuseExistingServer = !process.env.CI

const withEnv = (extra: Record<string, string>): Record<string, string> => ({
  ...(Object.fromEntries(Object.entries(process.env).filter(([, v]) => v !== undefined)) as Record<string, string>),
  ...extra,
})

export default defineConfig({
  testDir: './tests',
  timeout: 240_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1, // one shared Anvil chain: run the user journey sequentially
  retries: 0, // a retry would find the seeded orders already used
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: APP_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  // One browser: the journeys consume seeded demo orders on a single shared chain, so they run once per stack.
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      // Anvil + forge build + deploy of all contracts (the script the docker-compose anvil service runs), with
      // short court phases so a whole dispute fits in the test.
      command: 'sh ../contracts/script/anvil-entrypoint.sh',
      env: withEnv({
        CONTRACTS_DIR: '../contracts',
        ANVIL_HOST: '127.0.0.1',
        // Wide enough for slow CI runners: three jurors sign in and commit, then all three reveal.
        COURT_COMMIT_SECONDS: '90',
        COURT_REVEAL_SECONDS: '90',
        COURT_APPEAL_SECONDS: '15',
      }),
      port: 8545,
      reuseExistingServer,
      timeout: 180_000,
      stdout: 'pipe',
    },
    {
      // Fresh database, demo seed (waits for the contracts), then FastAPI with the indexer in the same process.
      // No keeper here: court phases follow the clock and the test executes the ruling from the dispute page.
      command:
        `${PYTHON} -m app.db.init --create-database --reset --yes && ${PYTHON} -m app.seed && ` +
        `${PYTHON} -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
      cwd: '../backend',
      env: withEnv({
        IPFS_MOCK: 'true',
        IPFS_CACHE_DIR: process.env.E2E_IPFS_CACHE_DIR ?? '../e2e/test-results/.ipfs-cache',
        DEMO_MODE: 'true',
        CORS_ORIGINS: `${APP_URL},http://localhost:5173`,
        DATABASE_URL,
        EMBED_INDEXER: 'true',
        RPC_URL: ANVIL_RPC_URL,
        ESCROW_CONTRACT_ADDRESS,
        ARBITRATOR_CONTRACT_ADDRESS: '',
        COURT_ADDRESSES: '',
        REDIS_URL: '',
        INDEXER_POLL_INTERVAL_SECONDS: '0.5',
        INDEXER_MAX_BACKOFF_SECONDS: '2',
        INDEXER_WAIT_SECONDS: '15',
        JWT_SECRET: process.env.JWT_SECRET ?? 'e2e-only-jwt-secret-not-for-production-use',
        SIWE_DOMAINS: `${new URL(APP_URL).host},localhost:5173`,
      }),
      url: `${API_URL}/health`,
      reuseExistingServer,
      timeout: 420_000,
    },
    {
      command: 'npm run build && npm run preview -- --host 127.0.0.1 --port 5173 --strictPort',
      cwd: '../frontend',
      env: withEnv({ VITE_API_URL: API_URL, VITE_RPC_URL_ANVIL: ANVIL_RPC_URL }),
      url: APP_URL,
      reuseExistingServer,
      timeout: 300_000,
    },
  ],
})
