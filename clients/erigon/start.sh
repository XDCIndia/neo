#!/usr/bin/env bash
# Starts Erigon from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-erigon}

# A small database limit: without it every node reserves terabytes of address space
[ "$HIVE_EXPECT_DEEP_REORGS" = 1 ] && export MAX_REORG_DEPTH=512
args=(--datadir "$data" --db.size.limit 2GB --prune.include-commitment-history --fakepow)
"$bin" "${args[@]}" init "$root/genesis.json"
[ -f "$root/chain.rlp" ] && { "$bin" "${args[@]}" import "$root/chain.rlp" || true; }
args+=(--externalcl --no-downloader --nodiscover --mcp.disable --port "${NEO_P2P_PORT:-30303}" --nat "extip:$ip"
  --private.api.addr "" --torrent.port "$(( ${NEO_P2P_PORT:-30303} % 20000 + 42000 ))"
  --http --http.addr "$ip" --http.port "${NEO_RPC_PORT:-8545}" --http.vhosts '*' --http.api admin,debug,trace,eth,net,txpool,web3
  --authrpc.addr "$ip" --authrpc.port "${NEO_ENGINE_PORT:-8551}" --authrpc.vhosts '*')
[ -f "$root/jwt.hex" ] && args+=(--authrpc.jwtsecret "$root/jwt.hex")
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")
exec "$bin" "${args[@]}"
