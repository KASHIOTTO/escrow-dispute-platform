#!/usr/bin/env bash
# Prepare the wallets a testnet demo needs, paid for by the deployer (run after deploy-testnet.sh):
#   - a keeper wallet (pays gas for deadlines and rulings)                     -> KEEPER_PRIVATE_KEY
#   - JUROR_COUNT juror wallets, each staked in all five courts               -> import into MetaMask to vote
#   - test ETH and JURY for your own MetaMask accounts (FUND_ADDRESSES)       -> client and contractor
#
#   set -a; . ./.env.testnet; set +a        # RPC_URL, DEPLOYER_PRIVATE_KEY, JURY_TOKEN_ADDRESS, COURT_ADDRESSES, FUND_ADDRESSES
#   contracts/script/testnet-accounts.sh
#
# New keys are saved to .testnet-wallets.env (git-ignored) and reused on later runs. Throwaway test keys only.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${RPC_URL:?set RPC_URL}"; : "${DEPLOYER_PRIVATE_KEY:?set DEPLOYER_PRIVATE_KEY}"
: "${JURY_TOKEN_ADDRESS:?set JURY_TOKEN_ADDRESS}"; : "${COURT_ADDRESSES:?set COURT_ADDRESSES}"
JUROR_COUNT="${JUROR_COUNT:-3}"
KEEPER_ETH="${KEEPER_ETH:-0.003ether}"
JUROR_ETH="${JUROR_ETH:-0.001ether}"
FUND_ETH="${FUND_ETH:-0.005ether}"
STAKE_PER_COURT=150000000000000000000          # 150 JURY (minimum 100)
JURY_PER_WALLET=1000000000000000000000         # 1,000 JURY
WALLETS=.testnet-wallets.env
send() { cast send --rpc-url "$RPC_URL" "$@" >/dev/null; }

new_key() {  # prints a fresh private key
  cast wallet new 2>&1 | awk '/Private key/ {print $3}'
}
touch "$WALLETS"
. "./$WALLETS"
if [ -z "${KEEPER_PRIVATE_KEY_GENERATED:-}" ]; then
  echo "KEEPER_PRIVATE_KEY_GENERATED=$(new_key)" >> "$WALLETS"
fi
for i in $(seq 1 "$JUROR_COUNT"); do
  var="JUROR_${i}_PRIVATE_KEY"
  grep -q "^$var=" "$WALLETS" || echo "$var=$(new_key)" >> "$WALLETS"
done
. "./$WALLETS"

KEEPER=$(cast wallet address "$KEEPER_PRIVATE_KEY_GENERATED")
echo "Funding keeper $KEEPER with $KEEPER_ETH"
send --private-key "$DEPLOYER_PRIVATE_KEY" "$KEEPER" --value "$KEEPER_ETH"

COURTS=$(echo "$COURT_ADDRESSES" | tr ',' '\n' | cut -d= -f2)
for i in $(seq 1 "$JUROR_COUNT"); do
  var="JUROR_${i}_PRIVATE_KEY"; key="${!var}"
  juror=$(cast wallet address "$key")
  echo "Juror $i $juror: funding and staking 150 JURY in each court"
  send --private-key "$DEPLOYER_PRIVATE_KEY" "$juror" --value "$JUROR_ETH"
  send --private-key "$DEPLOYER_PRIVATE_KEY" "$JURY_TOKEN_ADDRESS" "transfer(address,uint256)" "$juror" "$JURY_PER_WALLET"
  for court in $COURTS; do
    staked=$(cast call --rpc-url "$RPC_URL" "$court" "stakedBalance(address)(uint256)" "$juror" | awk '{print $1}')
    [ "$staked" != "0" ] && continue
    send --private-key "$key" "$JURY_TOKEN_ADDRESS" "approve(address,uint256)" "$court" "$STAKE_PER_COURT"
    send --private-key "$key" "$court" "stake(uint256)" "$STAKE_PER_COURT"
  done
done

for address in $(echo "${FUND_ADDRESSES:-}" | tr ',' ' '); do
  echo "Sending $FUND_ETH and 1,000 JURY to $address"
  send --private-key "$DEPLOYER_PRIVATE_KEY" "$address" --value "$FUND_ETH"
  send --private-key "$DEPLOYER_PRIVATE_KEY" "$JURY_TOKEN_ADDRESS" "transfer(address,uint256)" "$address" "$JURY_PER_WALLET"
done

echo
echo "# ---- put in .env.testnet ----"
echo "KEEPER_PRIVATE_KEY=$KEEPER_PRIVATE_KEY_GENERATED"
echo
echo "# ---- import into MetaMask (Add account or hardware wallet > Import account) to vote as jurors ----"
for i in $(seq 1 "$JUROR_COUNT"); do
  var="JUROR_${i}_PRIVATE_KEY"
  echo "Juror $i  $(cast wallet address "${!var}")  ${!var}"
done
