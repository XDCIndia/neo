#!/usr/bin/env bash
# Starts XDPoSChain from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-XDC}
"$bin" --datadir "$data" init "$root/genesis.json"
[ -f "$root/chain.rlp" ] && [ ! -f "$data/password" ] && { "$bin" --datadir "$data" --gcmode archive import "$root/chain.rlp" || true; }

args=(--datadir "$data" --port "${NEO_P2P_PORT:-30303}" --nodiscover --verbosity "${HIVE_LOGLEVEL:-3}"
  --syncmode full --gcmode archive --cache 64 --ipcdisable
  --http --http-addr "$ip" --http-port "${NEO_RPC_PORT:-8545}" --http-vhosts '*'
  --http-api eth,net,web3,admin,debug,txpool,XDPoS)
[ -n "$NEO_IP" ] && args+=(--nat "extip:$ip" --netrestrict 127.0.0.0/8)
[ -z "$NEO_IP" ] && args+=(--nat "extip:$(hostname -i | cut -d" " -f1)")
[ -n "$HIVE_NETWORK_ID" ] && args+=(--networkid "$HIVE_NETWORK_ID")

if [ -n "$HIVE_XDPOS_PRIVATEKEY" ]; then
  if [ ! -f "$data/password" ]; then       # after a crash the key is already there
    umask 077
    printf %s "$HIVE_XDPOS_PRIVATEKEY" > "$data/key"
    echo neo > "$data/password"
    "$bin" account import --lightkdf --datadir "$data" --password "$data/password" "$data/key"
    rm "$data/key"
  fi
  args+=(--unlock "$HIVE_MINER" --password "$data/password" --mine --miner-etherbase "$HIVE_MINER")
  [ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--miner-gaslimit "$HIVE_TARGET_GAS_LIMIT")
fi
exec "$bin" "${args[@]}"
