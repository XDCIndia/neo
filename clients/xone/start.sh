#!/usr/bin/env bash
# Starts xOne from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0}
mkdir -p "$data"

args=(--datadir "$data" --override.genesis "$root/genesis.json"
  --port "${NEO_P2P_PORT:-30303}" --nodiscover --verbosity "${HIVE_LOGLEVEL:-3}"
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}")
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip")

if [ -f "$root/jwt.hex" ]; then     # Ethereum with a consensus client
  args+=(--http.api eth,net,web3,admin,debug,txpool
    --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}" --authrpc.jwtsecret "$root/jwt.hex")
elif grep -q '"XDPoS"' "$root/genesis.json"; then
  args+=(--http.api eth,net,web3,admin,debug,txpool,XDPoS)
else
  args+=(--http.api eth,net,web3,admin,debug,txpool)
fi
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")
if [ -n "$HIVE_XDPOS_PRIVATEKEY" ]; then
  umask 077
  echo neo > "$data.password"
  printf %s "$HIVE_XDPOS_PRIVATEKEY" > "$data.key"
  "${NEO_BIN:-xone}" account import --lightkdf --keydir "$data.keys" --password "$data.password" "$data.key"
  rm "$data.key"
  args+=(--mine --miner.etherbase "$HIVE_MINER" --keystore "$(ls "$data.keys"/*)" --password "$data.password")
fi
exec "${NEO_BIN:-xone}" "${args[@]}"
