#!/usr/bin/env bash
# Starts Nethermind from /genesis.json. The variables are described in docs/clients.md.
set -e
root=${NEO_ROOT:-} data=${NEO_DATA:-/data} ip=${NEO_IP:-0.0.0.0} bin=${NEO_BIN:-nethermind}

# A folder of its own, or it takes the settings of a public network
mkdir -p "$data/configs" && echo '{}' > "$data/configs/neo.json"
modules=Debug,Eth,Subscribe,Trace,TxPool,Web3,Proof,Net,Parity,Health,Admin
args=(--config "$data/configs/neo.json" --datadir "$data" --Init.ChainSpecPath "$root/genesis.json" --Init.LogDirectory "$data/logs"
  --Init.DiscoveryEnabled false --Init.WebSocketsEnabled true
  --JsonRpc.Enabled true --JsonRpc.Host "$ip" --JsonRpc.Port "${NEO_RPC_PORT:-8545}" --JsonRpc.WebSocketsPort "${NEO_WS_PORT:-8546}"
  --JsonRpc.EnabledModules "$modules" --JsonRpc.EngineHost "$ip" --JsonRpc.EnginePort "${NEO_ENGINE_PORT:-8551}"
  --JsonRpc.IpcUnixDomainSocketPath ""
  --Network.P2PPort "${NEO_P2P_PORT:-30303}" --Network.DiscoveryPort "${NEO_P2P_PORT:-30303}" --Network.ExternalIp "$ip" --Network.LocalIp "$ip"
  --Merge.Enabled true --Sync.SnapSync false --Sync.FastSync false)
[ -f "$root/jwt.hex" ] && args+=(--JsonRpc.JwtSecretFile "$root/jwt.hex")
[ -f "$root/chain.rlp" ] && args+=(--Hive.Enabled true --Hive.ChainFile "$root/chain.rlp" --Hive.GenesisFilePath "$root/genesis.json")
[ -n "$HIVE_RPC_GASCAP" ] && args+=(--JsonRpc.GasCap "$HIVE_RPC_GASCAP")
[ -n "$HIVE_TARGET_GAS_LIMIT" ] && args+=(--Blocks.TargetBlockGasLimit "$HIVE_TARGET_GAS_LIMIT")
exec "$bin" "${args[@]}"
