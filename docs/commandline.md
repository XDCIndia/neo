# Command line

    python3 neo.py --sim <regex> --client <clients> [options]
    python3 neo.py list | view | matrix

The options have the names that hive uses.

| Option | Meaning |
|---|---|
| `--sim` | Regular expression on the simulator path. An exact path selects only that one |
| `--sim.limit suite/test` | Two regular expressions. The part before the first `/` selects suites |
| `--sim.parallelism N` | Clients tested at the same time (default 4) |
| `--sim.timelimit S` | Stop a simulator after S seconds. Its open tests become `ERROR` |
| `--sim.loglevel 0-5` | Log level of clients (default 3) |
| `--client` | Comma-separated clients, see below |
| `--client.bin NAME=PATH` | Local binary for a client |
| `--client.checktimelimit S` | Time a client may take to open its RPC port (default 180) |
| `--driver process\|docker` | Force how clients are started |
| `--config FILE` | Run file, see below |
| `--reference NAME\|URL` | What `differential` compares against |
| `--fixtures DIR` | Test files for `ethereum/statetest` |
| `--results-root DIR` | Where results go (default `workspace/logs`) |
| `--docker.pull`, `--docker.nocache REGEX`, `--docker.output` | As in hive |

Exit code: 0 all good, 1 a `FAIL`, an `ERROR`, a client that is not available or no check that ran,
2 a wrong command line.

## Clients

- `xone`: a definition in `clients/`
- `go-ethereum_v1.17.12`: the same with a Docker tag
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

## Results

Each suite gives one JSON file in hive's result format. `python3 neo.py view --logdir DIR` also opens
the result directory of a hive run. NEO adds `status` to each `summaryResult`; `pass` is true only for
`PASS`, so hive's own tools show `UNSUPPORTED` as a failed test.
