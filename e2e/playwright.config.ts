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
  timeout: 180_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1, // one shared Anvil chain: run the user journey sequentially
  retries: process.env.CI ? 1 : 0,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: APP_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'webkit', use: { ...devices['Desktop Safari'] } }
  ],
  webServer: [
    {
      // Anvil + forge build + deploy MilestoneEscrow (same script the docker-compose anvil service runs).
      command: 'sh ../contracts/script/anvil-entrypoint.sh',
      env: withEnv({ CONTRACTS_DIR: '../contracts', ANVIL_HOST: '127.0.0.1' }),
      port: 8545,
      reuseExistingServer,
      timeout: 180_000,
      stdout: 'pipe',
    },
    {
      // FastAPI + the chain indexer in one process (EMBED_INDEXER), on a freshly reset database. The deliverable
      // endpoint authorizes the contractor from indexed data, and IPFS_MOCK=true returns deterministic CIDv0s.
      command:
        `${PYTHON} -m app.db.init --create-database --reset --yes && ` +
        `${PYTHON} -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
      cwd: '../backend',
      env: withEnv({
        IPFS_MOCK: 'true',
        CORS_ORIGINS: `${APP_URL},http://localhost:5173`,
        DATABASE_URL,
        EMBED_INDEXER: 'true',
        RPC_URL: ANVIL_RPC_URL,
        ESCROW_CONTRACT_ADDRESS,
        ARBITRATOR_CONTRACT_ADDRESS: '',
        REDIS_URL: '', // in-memory indexer cursor: every run indexes the fresh Anvil chain from block 0
        INDEXER_POLL_INTERVAL_SECONDS: '0.5',
        INDEXER_MAX_BACKOFF_SECONDS: '2', // Anvil may still be deploying when the backend starts
        INDEXER_WAIT_SECONDS: '15',
        JWT_SECRET: process.env.JWT_SECRET ?? 'e2e-only-jwt-secret-not-for-production-use',
        SIWE_DOMAINS: `${new URL(APP_URL).host},localhost:5173`,
      }),
      url: `${API_URL}/health`,
      reuseExistingServer,
      timeout: 120_000,
    },
    {
      // Production Vite build with the E2E mock wallet connector compiled in.
      command: 'npm run build && npm run preview -- --host 127.0.0.1 --port 5173 --strictPort',
      cwd: '../frontend',
      env: withEnv({
        VITE_E2E: 'true',
        VITE_CHAIN: 'anvil',
        VITE_API_URL: API_URL,
        VITE_RPC_URL_ANVIL: ANVIL_RPC_URL,
        VITE_CONTRACT_ADDRESS: ESCROW_CONTRACT_ADDRESS,
      }),
      url: APP_URL,
      reuseExistingServer,
      timeout: 300_000,
    },
  ],
})
