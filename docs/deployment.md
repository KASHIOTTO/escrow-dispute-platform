# Deployment

Two targets share one codebase:

| Target | Chain | Command |
|---|---|---|
| Local demo | Anvil (31337), contracts deployed and demo data seeded automatically | `docker compose up --build` |
| Public testnet | Arbitrum Sepolia (421614) | `contracts/script/deploy-testnet.sh`, then `docker compose -f docker-compose.testnet.yml --env-file .env.testnet up --build -d` |

## Testnet deployment (Arbitrum Sepolia)

The contracts live on Arbitrum Sepolia; the web app, API, indexer and keeper run in Docker (your laptop for a demo,
or a VM for a public URL). Everyone signs in and pays with MetaMask.

**Wallets.** One throwaway **deployer** key with about 0.03 test ETH pays for everything else:

| Wallet | Created by | Gets | Used for |
|---|---|---|---|
| Deployer | you (a new MetaMask account; export its key) | ~0.03 ETH from a faucet | deploying, funding the others |
| Keeper | `testnet-accounts.sh` | 0.003 ETH | announcing court phases, executing rulings, settling deadlines |
| Juror 1-3 | `testnet-accounts.sh` | 0.001 ETH, 1,000 JURY, 150 JURY staked in each court | importing into MetaMask to vote |
| Your client and contractor accounts | you (MetaMask) | 0.005 ETH and 1,000 JURY each | the demo |

One full demo (two 0.001 ETH orders, one dispute) costs the client about 0.002 ETH. Arbitration fee: 0.0001 ETH.

1. **Deploy the contracts** (court timers 5 / 5 / 3 minutes):
   ```bash
   git submodule update --init --recursive
   export TESTNET_RPC_URL=https://sepolia-rollup.arbitrum.io/rpc
   export DEPLOYER_PRIVATE_KEY=0x...
   contracts/script/deploy-testnet.sh
   ```
2. **Configure**: `cp .env.testnet.example .env.testnet`; paste the printed lines; set `DEPLOYER_PRIVATE_KEY`,
   `FUND_ADDRESSES` (your MetaMask client and contractor addresses, comma-separated), `DB_PASSWORD` and
   `JWT_SECRET` (`openssl rand -hex 32`).
3. **Create and fund the other wallets**:
   ```bash
   set -a; . ./.env.testnet; set +a
   contracts/script/testnet-accounts.sh
   ```
   Put the printed `KEEPER_PRIVATE_KEY` in `.env.testnet`; import the three juror keys into MetaMask.
4. **Start**: `docker compose down` (if the local demo is running), then
   `docker compose -f docker-compose.testnet.yml --env-file .env.testnet up --build -d`, and open
   http://localhost:5173. No Anvil and no demo data here; the seeder refuses any chain but 31337.
5. **Public URL (optional)**: run the same on a VM behind HTTPS (for example Caddy:
   `pact.example.org { reverse_proxy :5173 }`, `api.pact.example.org { reverse_proxy :8000 }`) and set
   `PUBLIC_HOST=pact.example.org`, `PUBLIC_APP_URL=https://pact.example.org`,
   `PUBLIC_API_URL=https://api.pact.example.org`.

Rehearsed end to end against a local chain using Arbitrum Sepolia's chain id, with a MetaMask-style injected
wallet signing every message and transaction: sign-up, listing, order, funding, delivery, approval, review,
dispute, evidence, three jurors committing and revealing, and the keeper executing the ruling.

## Deployment plan

| Stage | What | Status |
|---|---|---|
| 1. Local integration | Full stack in Docker on Anvil, persistent volumes, seeded demo data | Done |
| 2. CI | Foundry, backend (unit, PostgreSQL, Redis, live-chain), Playwright journeys on every PR | Done |
| 3. Testnet | Contracts on Arbitrum Sepolia; app, API, indexer and keeper in Docker (laptop or VM behind HTTPS); optional Pinata for files | Ready to run (steps above; rehearsed with chain id 421614) |
| 4. Hardening before any mainnet | External contract audit, managed PostgreSQL/Redis with backups, keeper key in a secrets manager with balance alerts, RPC provider with SLA, Chainlink VRF for juror draws, monitoring of indexer lag (`GET /api/v1/chain/status`) | Planned |

Operations: `docker compose -f docker-compose.testnet.yml logs -f indexer keeper`; the indexer resumes from its
cursor in PostgreSQL after a restart, and delayed keeper jobs persist in Redis (append-only file).
