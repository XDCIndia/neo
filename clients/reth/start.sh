#!/usr/bin/env bash
# Starts reth from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-reth}

if [ -f "$root/chain.rlp" ]; then
  "$bin" init --datadir "$data" --chain "$root/genesis.json"
  "$bin" import --datadir "$data" --chain "$root/genesis.json" "$root/chain.rlp" || true
fi
args=(--datadir "$data" --chain "$root/genesis.json" --color never --log.file.max-files 0
  --addr "$ip" --port "${NEO_P2P_PORT:-30303}" --disable-discovery --nat "extip:$ip" --ipcdisable
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}" --http.api admin,debug,trace,eth,net,txpool,web3,testing
  --ws --ws.addr "$ip" --ws.port "${NEO_WS_PORT:-8546}" --ws.api debug,eth,net,web3
  --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}"
  --rpc.compute-state-root-for-eth-simulate --rpc.eth-proof-window 100000 --engine.cross-block-cache-size 64)
[ -f "$root/jwt.hex" ] && args+=(--authrpc.jwtsecret "$root/jwt.hex")
[ -n "$HIVE_NETWORK_ID" ] && args+=(--network-id "$HIVE_NETWORK_ID")
[ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--builder.gaslimit "$HIVE_TARGET_GAS_LIMIT")
exec "$bin" node "${args[@]}"
