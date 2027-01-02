#!/usr/bin/env bash
# Starts Besu. It needs Java 25: set NEO_BESU_JAVA_HOME if JAVA_HOME is older from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-besu}

[ -n "$NEO_BESU_JAVA_HOME" ] && export JAVA_HOME=$NEO_BESU_JAVA_HOME
export BESU_OPTS="-Xmx${NEO_BESU_HEAP:-700m} -XX:-FlightRecorder $BESU_OPTS"
peer=$ip; [ -n "$NEO_IP" ] && peer=127.0.0.1      # Besu only listens on an address that belongs to an interface
api=DEBUG,TRACE,ETH,NET,TXPOOL,WEB3,ADMIN
args=(--data-path="$data" --genesis-file="$root/genesis.json" --color-enabled=false --sync-mode=FULL --min-gas-price=1
  --discovery-enabled=false --p2p-host="$peer" --p2p-interface="$peer" --p2p-port="${NEO_P2P_PORT:-30303}" --nat-method=NONE
  --host-allowlist='*' --rpc-http-enabled --rpc-http-host="$ip" --rpc-http-port="${NEO_RPC_PORT:-8545}" --rpc-http-api=$api
  --rpc-ws-enabled --rpc-ws-host="$ip" --rpc-ws-port="${NEO_WS_PORT:-8546}" --rpc-ws-api=$api
  --engine-host-allowlist='*' --engine-rpc-port="${NEO_ENGINE_PORT:-8551}")
[ -f "$root/jwt.hex" ] && args+=(--engine-jwt-secret="$root/jwt.hex")
[ -n "$HIVE_NETWORK_ID" ] && args+=(--network-id="$HIVE_NETWORK_ID")
[ -n "$HIVE_RPC_GASCAP" ] && args+=(--rpc-gas-cap="$HIVE_RPC_GASCAP")
[ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--target-gas-limit="$HIVE_TARGET_GAS_LIMIT")
[ -f "$root/chain.rlp" ] && exec "$bin" "${args[@]}" blocks import --run --skip-pow-validation-enabled --from="$root/chain.rlp"
exec "$bin" "${args[@]}"
