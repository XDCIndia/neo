#!/usr/bin/env bash
# Starts geth from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-geth}
"$bin" --datadir "$data" init "$root/genesis.json"
[ -f "$root/chain.rlp" ] && { "$bin" --datadir "$data" --gcmode archive import "$root/chain.rlp" || true; }
if [ -d "$root/blocks" ]; then
  for f in $(ls "$root/blocks" | sort -n); do "$bin" --datadir "$data" --gcmode archive import "$root/blocks/$f" || true; done
fi

args=(--datadir "$data" --port "${NEO_P2P_PORT:-30303}" --verbosity "${HIVE_LOGLEVEL:-3}"
  --syncmode full --gcmode archive --cache 64 --ipcdisable
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}" --http.vhosts '*'
  --http.api eth,net,web3,admin,debug,txpool
  --ws --ws.addr "$ip" --ws.port "${NEO_WS_PORT:-8546}" --ws.api eth,net,web3,admin,debug,txpool
  --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}" --authrpc.vhosts '*')
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip" --nodiscover --netrestrict 127.0.0.0/8)
[ -f "$root/jwt.hex" ] && args+=(--authrpc.jwtsecret "$root/jwt.hex")
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")
[ -n "$HIVE_BOOTNODE" ] && args+=(--bootnodes "$HIVE_BOOTNODE")
exec "$bin" "${args[@]}"
