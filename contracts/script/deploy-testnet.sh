#!/usr/bin/env bash
# Deploy MilestoneEscrow, JuryToken and the five JurorCourts to a public testnet (default: Arbitrum Sepolia),
# then print the lines to paste into .env.testnet.
#
#   export TESTNET_RPC_URL=https://sepolia-rollup.arbitrum.io/rpc
#   export DEPLOYER_PRIVATE_KEY=0x...          # a throwaway key funded with test ETH; never a real wallet
#   contracts/script/deploy-testnet.sh
#
# Defaults suit a live demo: votes 5 min, reveals 5 min, appeals 3 min, arbitration fee 0.0001 ETH.
# Override with COURT_COMMIT_SECONDS, COURT_REVEAL_SECONDS, COURT_APPEAL_SECONDS, COURT_FEE_WEI.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${TESTNET_RPC_URL:?set TESTNET_RPC_URL}"
: "${DEPLOYER_PRIVATE_KEY:?set DEPLOYER_PRIVATE_KEY}"
export COURT_COMMIT_SECONDS="${COURT_COMMIT_SECONDS:-300}"
export COURT_REVEAL_SECONDS="${COURT_REVEAL_SECONDS:-300}"
export COURT_APPEAL_SECONDS="${COURT_APPEAL_SECONDS:-180}"
export COURT_FEE_WEI="${COURT_FEE_WEI:-100000000000000}"

CHAIN_ID=$(cast chain-id --rpc-url "$TESTNET_RPC_URL")
echo "Deploying to chain $CHAIN_ID ..."
forge script script/Deploy.s.sol:Deploy --rpc-url "$TESTNET_RPC_URL" --private-key "$DEPLOYER_PRIVATE_KEY" \
  --broadcast --slow

python3 - "broadcast/Deploy.s.sol/$CHAIN_ID/run-latest.json" "$CHAIN_ID" <<'PY'
import json, subprocess, sys
def checksum(address):
    return subprocess.run(["cast", "to-check-sum-address", address], capture_output=True, text=True, check=True).stdout.strip()
run = json.load(open(sys.argv[1]))
created = [(t["contractName"], checksum(t["contractAddress"])) for t in run["transactions"] if t.get("transactionType") == "CREATE"]
blocks = [int(r["blockNumber"], 16) for r in run["receipts"]]
escrow = next(a for n, a in created if n == "MilestoneEscrow")
token = next(a for n, a in created if n == "JuryToken")
courts = [a for n, a in created if n == "JurorCourt"]
keys = ["design", "tech", "media", "writing", "business"]
print("\n# ---- paste into .env.testnet ----")
print(f"DEPLOYER_ADDRESS={checksum(run['transactions'][0]['transaction']['from'])}")
print(f"CHAIN_ID={sys.argv[2]}")
print(f"ESCROW_CONTRACT_ADDRESS={escrow}")
print(f"JURY_TOKEN_ADDRESS={token}")
print("COURT_ADDRESSES=" + ",".join(f"{k}={a}" for k, a in zip(keys, courts)))
print(f"INDEXER_START_BLOCK={min(blocks)}")
PY
