#!/bin/sh
# Boots a local Anvil node, then compiles and deploys MilestoneEscrow.sol into it.
# Used by the `anvil` service in docker-compose.yml and by the Playwright E2E web server.
set -eu

CONTRACTS_DIR="${CONTRACTS_DIR:-/contracts}"
ANVIL_HOST="${ANVIL_HOST:-0.0.0.0}"
ANVIL_PORT="${ANVIL_PORT:-8545}"
ANVIL_CHAIN_ID="${ANVIL_CHAIN_ID:-31337}"
RPC_URL="http://127.0.0.1:${ANVIL_PORT}"
# Anvil's well-known account #0 key. Local development only; never use on a public network.
DEPLOYER_PRIVATE_KEY="${DEPLOYER_PRIVATE_KEY:-0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80}"
EXPECTED_ADDRESS="${ESCROW_CONTRACT_ADDRESS:-0x5FbDB2315678afecb367f032d93F642f64180aa3}"

anvil --host "$ANVIL_HOST" --port "$ANVIL_PORT" --chain-id "$ANVIL_CHAIN_ID" &
ANVIL_PID=$!
trap 'kill -TERM "$ANVIL_PID" 2>/dev/null || true' INT TERM

i=0
until cast chain-id --rpc-url "$RPC_URL" >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 120 ]; then
    echo "[anvil-entrypoint] Anvil did not become ready on $RPC_URL" >&2
    exit 1
  fi
  sleep 0.5
done

# Build in a writable copy so a read-only bind mount (and host file ownership) is never touched.
WORKDIR="$(mktemp -d)"
cp -R "$CONTRACTS_DIR"/. "$WORKDIR"/
cd "$WORKDIR"
rm -rf out cache broadcast

if [ ! -f lib/forge-std/src/Script.sol ]; then
  echo "[anvil-entrypoint] contracts/lib/forge-std is empty. Run: git submodule update --init --recursive" >&2
  exit 1
fi

echo "[anvil-entrypoint] Compiling and deploying MilestoneEscrow.sol to $RPC_URL"
forge script script/Deploy.s.sol:Deploy \
  --rpc-url "$RPC_URL" \
  --private-key "$DEPLOYER_PRIVATE_KEY" \
  --broadcast

CODE="$(cast code "$EXPECTED_ADDRESS" --rpc-url "$RPC_URL")"
if [ "$CODE" = "0x" ]; then
  echo "[anvil-entrypoint] WARNING: no code at $EXPECTED_ADDRESS; update ESCROW_CONTRACT_ADDRESS/VITE_CONTRACT_ADDRESS to the address logged above." >&2
else
  echo "[anvil-entrypoint] MilestoneEscrow is live at $EXPECTED_ADDRESS"
fi

wait "$ANVIL_PID"
