# Simulators

A simulator is a program in `simulators/<path>/` that talks to NEO over HTTP. Any language will do.

`simulator.json` says how to run it:

```json
{"description": "One line for `neo.py list`", "run": ["python3", "main.py"]}
```

A simulator without `run` needs a `Dockerfile`, as in hive.

## In Python

```python
from simlib import Simulation, Unclear, expect, num
from simlib.targets import running

sim = Simulation()

def gas_price(node):
    price = num(node.rpc("eth_gasPrice"))
    expect(price > 0, "the gas price is 0")      # raises Fail
    return f"{price} wei"                        # becomes the details of the PASS

def test(client):
    with running(suite, client) as node:         # a live node, or a fresh one on a test chain
        suite.check(node, "gas price", lambda: gas_price(node))

with sim.suite("my-suite", "What this suite is for.") as suite:
    sim.each(sim.clients("eth1"), test)
```

A check that returns is a `PASS`. For another grade it raises `Fail`, `Unsupported`, `Unclear`,
`NotTested` or `NotApplicable`. An RPC error "method not found" becomes `UNSUPPORTED`, any other RPC
error `UNCLEAR`, and a network failure `ERROR`. Do not turn doubt into `FAIL`.

- `simlib`: suites, clients, RPC with retries, Engine API with JWT
- `simlib.eth`: keccak, RLP, signing and recovery
- `simlib.chains`: test genesis files for Ethereum and XDPoS
- `simlib.xdpos`: quorum certificates and committees

## HTTP API

NEO follows [hive's simulation API](https://github.com/ethereum/hive/blob/master/docs/simulators.md):
the same routes, bodies and `HIVE_*` variables. It adds only optional fields:

| Where | Field | Meaning |
|---|---|---|
| End a test | `status` | One of the seven grades. Without it, `pass` decides |
| Start a client | `rpc`, `engine` | URLs that work from outside a container |
| `GET /clients` | `meta.driver`, `meta.reference`, `meta.arg` | How it runs, what to compare with, its command-line name |

Networks are real only with Docker. With the process driver all clients share the host's network, and a
request to disconnect one gives error 501.
