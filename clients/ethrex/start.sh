#!/usr/bin/env bash
# Starts ethrex from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-ethrex}

args=(--datadir "$data" --network "$root/genesis.json" --log.color never)
[ -f "$root/chain.rlp" ] && { "$bin" "${args[@]}" import "$root/chain.rlp" || true; }
args+=(--syncmode full --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}" --http.api eth,net,web3,debug,admin,txpool
  --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}" --ipcpath "$data/ethrex.ipc"
  --p2p.addr "$ip" --p2p.port "${NEO_P2P_PORT:-30303}" --discovery.port "${NEO_P2P_PORT:-30303}"
  --p2p.discv4 false --p2p.discv5 false)
[ -n "$NEO_IP" ] && args+=(--nat.extip "$ip")
[ -f "$root/jwt.hex" ] && args+=(--authrpc.jwtsecret "$root/jwt.hex")
[ -n "$HIVE_RPC_GASCAP" ] && args+=(--rpc.gascap "$HIVE_RPC_GASCAP")
[ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--builder.gas-limit "$HIVE_TARGET_GAS_LIMIT")
exec "$bin" "${args[@]}"
