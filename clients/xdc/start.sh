#!/usr/bin/env bash
# Starts XDPoSChain from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-XDC}
"$bin" --datadir "$data" init "$root/genesis.json"

args=(--datadir "$data" --port "${NEO_P2P_PORT:-30303}" --nodiscover --verbosity "${HIVE_LOGLEVEL:-3}"
  --syncmode full --gcmode archive --cache 64 --ipcdisable
  --http --http-addr "$ip" --http-port "${NEO_RPC_PORT:-8545}" --http-vhosts '*'
  --http-api eth,net,web3,admin,debug,txpool,XDPoS)
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip" --netrestrict 127.0.0.0/8)
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")

if [ -n "$HIVE_XDPOS_PRIVATEKEY" ]; then
  umask 077
  echo neo > "$data/password"
  printf %s "$HIVE_XDPOS_PRIVATEKEY" > "$data/key"
  "$bin" account import --datadir "$data" --password "$data/password" "$data/key"
  rm "$data/key"
  args+=(--unlock "$HIVE_MINER" --password "$data/password" --mine --miner-etherbase "$HIVE_MINER")
fi
exec "$bin" "${args[@]}"
