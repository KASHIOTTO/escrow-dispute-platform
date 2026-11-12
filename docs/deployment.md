# Deployment

Two targets share one codebase:

| Target | Chain | Command |
|---|---|---|
| Local demo | Anvil (31337), contracts deployed and demo data seeded automatically | `docker compose up --build` |
| Public testnet | Arbitrum Sepolia (421614) | `contracts/script/deploy-testnet.sh`, then `docker compose -f docker-compose.testnet.yml --env-file .env.testnet up --build -d` |

## Testnet deployment (Arbitrum Sepolia)

Needs: Foundry, Docker, a host with a public address (any small VM), two throwaway wallets with Sepolia test ETH
(bridge from Ethereum Sepolia or use an Arbitrum Sepolia faucet): a **deployer** and a **keeper**.

1. **Deploy the contracts** (escrow, JURY token, five courts; court timers 1 h / 1 h / 30 min):
   ```bash
   git submodule update --init --recursive
   export TESTNET_RPC_URL=https://sepolia-rollup.arbitrum.io/rpc
   export DEPLOYER_PRIVATE_KEY=0x...
   contracts/script/deploy-testnet.sh
   ```
   It prints `CHAIN_ID`, `ESCROW_CONTRACT_ADDRESS`, `JURY_TOKEN_ADDRESS`, `COURT_ADDRESSES` and `INDEXER_START_BLOCK`.
2. **Configure**: `cp .env.testnet.example .env.testnet`, paste those lines, and set `KEEPER_PRIVATE_KEY`,
   `DB_PASSWORD`, `JWT_SECRET` (`openssl rand -hex 32`), `PINATA_JWT`, and the public URLs (`PUBLIC_HOST`,
   `PUBLIC_APP_URL`, `PUBLIC_API_URL`).
3. **Start**: `docker compose -f docker-compose.testnet.yml --env-file .env.testnet up --build -d`.
   No Anvil and no demo data: `DEMO_MODE` is off and the seeder refuses any chain but 31337.
4. **HTTPS**: put a reverse proxy in front (for example Caddy: `pact.example.org { reverse_proxy :5173 }` and
   `api.pact.example.org { reverse_proxy :8000 }`). MetaMask and SIWE need the site's real host in `PUBLIC_HOST`.
5. **Jurors**: each court needs at least 3 wallets staking ≥ 100 JURY before a dispute can be raised. Each juror
   claims 1,000 JURY on the Jury duty page ("Get 1,000 test JURY") and stakes in the courts they serve.

Users sign in with MetaMask on Arbitrum Sepolia; the app asks the wallet to switch networks when needed.

## Deployment plan

| Stage | What | Status |
|---|---|---|
| 1. Local integration | Full stack in Docker on Anvil, persistent volumes, seeded demo data | Done |
| 2. CI | Foundry, backend (unit, PostgreSQL, Redis, live-chain), Playwright journeys on every PR | Done |
| 3. Testnet | Contracts on Arbitrum Sepolia, backend/indexer/keeper/frontend on one VM behind HTTPS, Pinata for files | Ready to run (steps above; rehearsed against a local chain with chain id 421614) |
| 4. Hardening before any mainnet | External contract audit, managed PostgreSQL/Redis with backups, keeper key in a secrets manager with balance alerts, RPC provider with SLA, Chainlink VRF for juror draws, monitoring of indexer lag (`GET /api/v1/chain/status`) | Planned |

Operations: `docker compose -f docker-compose.testnet.yml logs -f indexer keeper`; the indexer resumes from its
cursor in PostgreSQL after a restart, and delayed keeper jobs persist in Redis (append-only file).
