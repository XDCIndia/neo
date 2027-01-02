# Clients

A client is a folder in `clients/`.

| File | Purpose |
|---|---|
| `client.json` | Description, roles, and the binary or the URL |
| `start.sh` | Starts the client in the foreground |
| `bin/` | Scripts that simulators may run, such as `enode.sh`. In Docker they are in `/hive-bin` |
| `Dockerfile` | Only for the Docker driver |

## client.json

| Key | Meaning |
|---|---|
| `roles` | What the client can do, see below |
| `rpc` | URL of a running node. Then no other file is needed |
| `binary`, `binary_env`, `version_args` | Name on `PATH`, variable with its path, arguments that print the version |
| `env` | Variables that are always set |
| `genesis_defaults` | Fields to add to the genesis where its section exists and the field does not |
| `free_ports` | `true`: the client does not start if another node, also on another address, has the same port |
| `reference` | The client that `differential` compares this one with |

| Role | Meaning |
|---|---|
| `eth1` | JSON-RPC on port 8545 |
| `engine` | Engine API on port 8551, with the secret from `/jwt.hex` |
| `xdpos` | Serves the `XDPoS` namespace and can follow an XDPoS chain |
| `xdpos-validator` | Can also produce blocks, with the key in `HIVE_XDPOS_PRIVATEKEY` |
| `statetest` | Has `bin/statetest.sh FILE`, which prints a list of `{name, pass, fork, error}`. With `stateRoot` in it, `fuzz/statetest` can say more about a difference |

NEO adds `live` to running nodes and `launch` to clients that it starts.

## start.sh

One script serves both drivers. The process driver sets these variables; in Docker they are empty, so
give each a default.

| Variable | Default | Meaning |
|---|---|---|
| `NEO_ROOT` | empty | Folder that may hold `/genesis.json`, `/jwt.hex`, `/chain.rlp`, `/blocks` |
| `NEO_DATA` | `/data` | Data directory |
| `NEO_BIN` | client name | Path of the binary |
| `NEO_IP` | `0.0.0.0` | Address to listen on. On Linux every node gets its own `127.x.y.z` |
| `NEO_RPC_PORT`, `NEO_WS_PORT`, `NEO_ENGINE_PORT`, `NEO_P2P_PORT` | 8545, 8546, 8551, 30303 | Ports |
| `HIVE_*` | | From the simulator, as in hive |

NEO applies the `HIVE_FORK_*` variables to the genesis itself, so the script needs no `jq`.

Discovery must be off for test networks. Simulators connect the nodes with `admin_addPeer`.
