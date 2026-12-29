#!/usr/bin/env bash
# Starts the XDC fork of geth from /genesis.json, as a follower. See docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-geth-xdc}
"$bin" --datadir "$data" init "$root/genesis.json"
args=(--datadir "$data" --port "${NEO_P2P_PORT:-30303}" --nodiscover --verbosity "${HIVE_LOGLEVEL:-3}"
  --syncmode full --gcmode archive --cache 64 --ipcdisable
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}" --http.vhosts '*'
  --http.api eth,net,web3,admin,debug,txpool,XDPoS
  --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}")
# This fork reports every XDPoS node to a public stats server unless it gets another address.
args+=(--ethstats "neo:none@127.0.0.1:9")
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip" --netrestrict 127.0.0.0/8)
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")
exec "$bin" "${args[@]}"
