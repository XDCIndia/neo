# NEO

> An adaptive Web3 client framework built to evolve beyond conventional boundaries.
>
> Inspired by Neo from *The Matrix*, NEO represents adaptability, intelligence, and the
> ability to navigate and transcend system limitations.

NEO runs one set of tests against any EVM execution client and shows which features each
client really has. It works the way [hive](https://github.com/ethereum/hive) does: small
*simulators* start *clients*, test them and report the results. It adds what hive does not have:

- **Live nodes are clients too.** Test a public endpoint, or a node that you already run.
- **Seven grades, not two.** "This client lacks the feature" is not the same as "it is wrong".
- **A feature matrix.** Every check against every client, with the evidence behind each cell.
- **Client against client.** Blocks, receipts and reply formats, compared field by field.
- **XDPoS.** Finality, quorum certificates, and a private network with failing validators.

NEO needs Python 3.9 or later and nothing else. Docker is optional.

## Quick start

```bash
git clone https://github.com/XDCIndia/neo && cd neo

python3 neo.py list                                               # simulators and clients
python3 neo.py --sim smoke --client monad-testnet,xdc-apothem     # needs no local client
python3 neo.py --sim features --client monad-testnet,xdc-apothem
python3 neo.py view                                               # http://127.0.0.1:8080
python3 neo.py matrix                                             # workspace/matrix.html, .md, .json
```

Test a node that is already running:

```bash
python3 neo.py --sim features --client mynode=http://127.0.0.1:8545
python3 neo.py --sim xdpos/consensus --client mynode:eth1+xdpos=http://127.0.0.1:8545
```

Let NEO start the clients from local binaries (Linux, macOS or WSL):

```bash
export NEO_XDC_BIN=~/XDPoSChain/build/bin/XDC NEO_XONE_BIN=~/bin/xone
python3 neo.py --sim xdpos/network --client xdc,xone
```

## Simulators

| Simulator | What it does |
|---|---|
| `smoke` | Does the client start, answer, load its genesis and move? |
| `features/rpc` | JSON-RPC methods, and the form of every reply |
| `features/evm` | Opcodes, precompiles and system contracts, by fork |
| `differential` | Clients on one chain: blocks, transactions, receipts, balances, reply fields |
| `xdpos/consensus` | Read-only XDPoS V2 rules. NEO recovers the signers of each quorum certificate itself |
| `xdpos/network` | 4 validators and followers: finality with 1 down, no finality with 2 down, recovery |
| `ethereum/engine` | Engine API: every client builds blocks, all others must accept them; bad payloads must fail |
| `ethereum/statetest` | Official Ethereum state tests, through the client's own runner |

## Grades

| Grade | Meaning |
|---|---|
| `PASS` | Checked, and right |
| `FAIL` | Checked, and wrong |
| `UNSUPPORTED` | The client says that it does not have this feature |
| `UNCLEAR` | The answer proves nothing either way |
| `ERROR` | The check could not run: network trouble, a crash, bad setup |
| `NOT TESTED` | Something that the check needs was not there |
| `N/A` | The check has no meaning for this client |

`FAIL` and `ERROR` make the exit code 1.

## What a result means

- `PASS` in `features` is one right answer to one input. It is a smoke test of that feature, not
  conformance. For conformance use `ethereum/statetest`, or hive with the execution-spec-tests.
- `UNSUPPORTED` on a public endpoint can mean that its operator closed the method.
- A `FAIL` in `differential` says that two clients differ. It does not say which one is wrong.

## Status

The process and endpoint drivers have been run with real clients. The **Docker driver is new and has
not been run on a Docker host yet**. hive's own `smoke/genesis` simulator runs on NEO's API
unchanged; other hive simulators have not been tried. Not covered: devp2p messages, network
partitions, load, and the XDPoS V1 to V2 switch (V1 needs a full 900-block epoch).

## Documentation

[Command line](docs/commandline.md) · [Add a client](docs/clients.md) ·
[Write a simulator](docs/simulators.md)

Run the self-tests with `python3 -m unittest discover tests`.
