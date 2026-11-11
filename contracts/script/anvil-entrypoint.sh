#!/bin/sh
# Boots a local Anvil node and deploys the Pact contracts into it (MilestoneEscrow, JuryToken, the JurorCourts).
# Used by the `anvil` service in docker-compose.yml and by the Playwright E2E web server.
#
# With ANVIL_STATE_DIR set, the chain is persistent: Anvil loads <dir>/state.json on start and saves it on exit
# (and every ANVIL_STATE_INTERVAL seconds), so agreements survive restarts just like the database does.
# Contracts are deployed only when the chain does not have them yet.
set -eu

CONTRACTS_DIR="${CONTRACTS_DIR:-/contracts}"
ANVIL_HOST="${ANVIL_HOST:-0.0.0.0}"
ANVIL_PORT="${ANVIL_PORT:-8545}"
ANVIL_CHAIN_ID="${ANVIL_CHAIN_ID:-31337}"
ANVIL_ACCOUNTS="${ANVIL_ACCOUNTS:-40}"
ANVIL_STATE_DIR="${ANVIL_STATE_DIR:-}"
ANVIL_STATE_INTERVAL="${ANVIL_STATE_INTERVAL:-15}"
RPC_URL="http://127.0.0.1:${ANVIL_PORT}"
# Anvil's well-known account #0 key. Local development only; never use on a public network.
DEPLOYER_PRIVATE_KEY="${DEPLOYER_PRIVATE_KEY:-0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80}"
EXPECTED_ADDRESS="${ESCROW_CONTRACT_ADDRESS:-0x5FbDB2315678afecb367f032d93F642f64180aa3}"

set -- --host "$ANVIL_HOST" --port "$ANVIL_PORT" --chain-id "$ANVIL_CHAIN_ID" --accounts "$ANVIL_ACCOUNTS"
if [ -n "$ANVIL_STATE_DIR" ]; then
  mkdir -p "$ANVIL_STATE_DIR"
  set -- "$@" --state "$ANVIL_STATE_DIR/state.json" --state-interval "$ANVIL_STATE_INTERVAL"
  echo "[anvil-entrypoint] Persistent chain state: $ANVIL_STATE_DIR/state.json"
fi

anvil "$@" &
ANVIL_PID=$!
# Forward the stop signal and wait, so Anvil gets to write its state file before the container exits.
trap 'kill -TERM "$ANVIL_PID" 2>/dev/null || true; wait "$ANVIL_PID" 2>/dev/null || true; exit 0' INT TERM

i=0
until cast chain-id --rpc-url "$RPC_URL" >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 120 ]; then
    echo "[anvil-entrypoint] Anvil did not become ready on $RPC_URL" >&2
    exit 1
  fi
  sleep 0.5
done

CODE="$(cast code "$EXPECTED_ADDRESS" --rpc-url "$RPC_URL")"
if [ "$CODE" != "0x" ]; then
  echo "[anvil-entrypoint] Contracts already deployed (MilestoneEscrow at $EXPECTED_ADDRESS); skipping deployment"
else
  # Build in a writable copy so a read-only bind mount (and host file ownership) is never touched.
  WORKDIR="$(mktemp -d)"
  cp -R "$CONTRACTS_DIR"/. "$WORKDIR"/
  cd "$WORKDIR"
  rm -rf out cache broadcast

  if [ ! -f lib/forge-std/src/Script.sol ]; then
    echo "[anvil-entrypoint] contracts/lib/forge-std is empty. Run: git submodule update --init --recursive" >&2
    exit 1
  fi

  echo "[anvil-entrypoint] Compiling and deploying the Pact contracts to $RPC_URL"
  forge script script/Deploy.s.sol:Deploy \
    --rpc-url "$RPC_URL" \
    --private-key "$DEPLOYER_PRIVATE_KEY" \
    --broadcast

  CODE="$(cast code "$EXPECTED_ADDRESS" --rpc-url "$RPC_URL")"
  if [ "$CODE" = "0x" ]; then
    echo "[anvil-entrypoint] ERROR: no code at $EXPECTED_ADDRESS after deployment." >&2
    echo "[anvil-entrypoint] The deployer account was used before deploying; reset the chain (docker compose down -v)." >&2
    exit 1
  fi
  echo "[anvil-entrypoint] MilestoneEscrow is live at $EXPECTED_ADDRESS"
fi

wait "$ANVIL_PID"
