import { defineConfig, devices } from '@playwright/test'

const ANVIL_RPC_URL = process.env.ANVIL_RPC_URL ?? 'http://127.0.0.1:8545'
const ESCROW_CONTRACT_ADDRESS = process.env.ESCROW_CONTRACT_ADDRESS ?? '0x5FbDB2315678afecb367f032d93F642f64180aa3'
const API_URL = process.env.E2E_API_URL ?? 'http://127.0.0.1:8000'
const APP_URL = process.env.E2E_APP_URL ?? 'http://127.0.0.1:5173'
const PYTHON = process.env.PYTHON ?? 'python'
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
      // FastAPI with IPFS_MOCK=true: uploads return a deterministic CIDv0 instead of calling Pinata.
      command: `${PYTHON} -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
      cwd: '../backend',
      env: withEnv({ IPFS_MOCK: 'true', CORS_ORIGINS: `${APP_URL},http://localhost:5173` }),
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
