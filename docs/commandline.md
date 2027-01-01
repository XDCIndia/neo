# Command line

    python3 neo.py --sim <regex> --client <clients> [options]
    python3 neo.py list | view | matrix | compare | fixtures

The options have the names that hive uses.

| Option | Meaning |
|---|---|
| `--sim` | Regular expression on the simulator path. An exact path selects only that one |
| `--sim.limit suite/test` | Two regular expressions. The part before the first `/` selects suites |
| `--sim.parallelism N` | Clients tested at the same time (default 4) |
| `--sim.timelimit S` | Stop a simulator after S seconds. Its open tests become `ERROR` |
| `--hive DIR` | A checkout of ethereum/hive. Adds its simulators, as `hive/<path>`, and its clients, also beacon nodes and validator clients |
| `--hive.clients` | Take a client from the hive checkout even if NEO has its own definition |
| `--sim.buildarg NAME=VALUE` | Build argument for simulator images, such as `tag=v20.0.2` for the EELS tests |
| `--sim.randomseed N` | Seed for random tests. The same seed gives the same test |
| `--set NAME=VALUE` | Setting for a simulator, see below |
| `--sim.loglevel 0-5` | Log level of clients (default 3) |
| `--client` | Comma-separated clients, see below |
| `--client.bin NAME=PATH` | Local binary for a client |
| `--client.checktimelimit S` | Time a client may take to open its RPC port (default 180) |
| `--driver process\|docker` | Force how clients are started |
| `--config FILE` | Run file, see below |
| `--reference NAME\|URL` | What `differential` compares against |
| `--fixtures DIR` | Test files for `ethereum/statetest` and `ethereum/blocktest`; `neo fixtures` downloads them |
| `--results-root DIR` | Where results go (default `workspace/logs`) |
| `--docker.pull`, `--docker.nocache REGEX`, `--docker.output` | As in hive |

Exit code: 0 all good, 1 a `FAIL`, an `ERROR`, a client that is not available or no check that ran,
2 a wrong command line.

## Clients

- `xone`: a definition in `clients/`
- `go-ethereum_v1.17.12`: the same with a Docker tag
- `besu`, `reth`, ...: hive's definitions, with `--hive`. They run in Docker and cannot run XDPoS
- `name=http://host:port`: any running node
- `name:eth1+xdpos=http://host:port`: a running node with more roles

NEO starts a client from a local binary if it finds one (`--client.bin`, then the variable
`NEO_<CLIENT>_BIN`, then `PATH`), else with Docker.

If a URL has a path, a query or a password, it may hold an API key. Results show only its host.

## Run file

JSON, with the same entries as hive's YAML file:

```json
[
  {"client": "go-ethereum", "nametag": "old", "build_args": {"tag": "v1.16.0"}},
  {"client": "mynode", "rpc": "http://127.0.0.1:8545", "roles": ["eth1", "xdpos"]},
  {"simulator": "smoke"}
]
```

The `clients.json` format of xcheck 0.1, from which NEO grew, still works if it only has `rpc` entries.

## Settings

| Simulator | `--set` |
|---|---|
| `fuzz/evm` | `cases` (300, or no limit if you give `seconds`), `seconds` for each part, `first`, `batch` (programs in one request), `replay=FILE`, `live=yes` (also fuzz nodes that NEO did not start) |
| `fuzz/statetest` | `seconds` for each pair (20), `cases`, `first`, `lanes`, `forks`, `geth-src=DIR`, `xdc-src=DIR`, `revme=PATH` |
| `xdpos/chaos` | `runs`, `schedule=FILE` (run a saved one again), `shrink=yes`, `network=FILE` |
| `xdpos/twins`, `xdpos/sync`, `xdpos/playbook` | `network=FILE`; `blocks`; `plan=FILE` |
| `xdpos/p2p` | `seconds` (time for finality to move again), `rounds` (broken messages of each kind), `network=FILE` |
| `load/tx` | `count`, `per_second`, `max_pending`, `wallets`, `network=FILE` |
| `load/rpc` | `rates=1,4,16,64`, `seconds`, `methods`, `max_p99` (ms), `live=yes` (at most 4 calls a second) |
| `ethereum/reorg`, `ethereum/sync` | `depth`; `blocks` |
| `ethereum/rpc-compat` | `tests=DIR` |
| `ethereum/blocktest` | `seconds` for each folder, `strict=yes` (a refusal for another reason fails) |

What a simulator finds (a fuzz case, a fault schedule with its record) is saved in `findings/` in the results directory.

## Official test files

    python3 neo.py fixtures tests@v21.0.3 --only blockchain_tests_engine/for_prague
    python3 neo.py fixtures rpc

Prints the folder, for `--fixtures` or `--set tests=`. A release is read as a stream (about 1 GB), its
checksum is verified, and only the chosen folder is kept in `~/.cache/neo/fixtures` (or `NEO_CACHE`).

## Compare two runs

    python3 neo.py compare OLD NEW
    python3 neo.py compare --write known.json RESULTS     # note the failures of today
    python3 neo.py compare --baseline known.json RESULTS

`OLD`, `NEW` and `RESULTS` are result folders or `matrix.json` files. The exit code is 1 only for a new failure, or for a
known one whose `until` date has passed. A known failure stays a `FAIL` in the results.

## Results

Each suite gives one JSON file in hive's result format. `python3 neo.py view --logdir DIR` also opens
the result directory of a hive run. NEO adds `status` to each `summaryResult`; `pass` is true only for
`PASS`, so hive's own tools show `UNSUPPORTED` as a failed test.
