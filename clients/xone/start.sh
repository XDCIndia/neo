#!/usr/bin/env bash
# Starts xOne from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0}
mkdir -p "$data"
[ -f "$root/chain.rlp" ] && [ ! -f "$data.password" ] && { "${NEO_BIN:-xone}" --datadir "$data" --override.genesis "$root/genesis.json" import "$root/chain.rlp" || true; }

args=(--datadir "$data" --override.genesis "$root/genesis.json"
  --port "${NEO_P2P_PORT:-30303}" --nodiscover --verbosity "${HIVE_LOGLEVEL:-3}"
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}"
  # No rate limits: a test sends more calls than a user
  --rpc.bucket.burst 1000000 --rpc.bucket.rate 1000000 --rpc.bucket.global.burst 1000000 --rpc.bucket.global.rate 1000000
  --rpc.logs.maxresults 0 --rpc.rangelimit 0 --rpc.batch-response-max-size 67108864)
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip")

if [ -f "$root/jwt.hex" ]; then     # Ethereum with a consensus client
  args+=(--http.api eth,net,web3,admin,debug,txpool,testing
    --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}" --authrpc.jwtsecret "$root/jwt.hex")
elif grep -q '"XDPoS"' "$root/genesis.json"; then
  args+=(--http.api eth,net,web3,admin,debug,txpool,XDPoS)
else
  args+=(--http.api eth,net,web3,admin,debug,txpool)
fi
[ "$HIVE_EXPECT_DEEP_REORGS" = 1 ] && args+=(--engine.maxreorgdepth 512)
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")
if [ -n "$HIVE_XDPOS_PRIVATEKEY" ]; then
  if [ ! -f "$data.password" ]; then       # after a crash the key is already there
    umask 077
    printf %s "$HIVE_XDPOS_PRIVATEKEY" > "$data.key"
    echo neo > "$data.password"
    "${NEO_BIN:-xone}" account import --lightkdf --keydir "$data.keys" --password "$data.password" "$data.key"
    rm "$data.key"
  fi
  args+=(--mine --miner.etherbase "$HIVE_MINER" --keystore "$(ls "$data.keys"/*)" --password "$data.password")
  [ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--miner.gaslimit "$HIVE_TARGET_GAS_LIMIT" --miner.gasfloor "$HIVE_TARGET_GAS_LIMIT")
fi
exec "${NEO_BIN:-xone}" "${args[@]}"
