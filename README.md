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

Run hive's own simulators, with the official Ethereum tests, and hive's clients (needs Docker):

```bash
git clone --depth 1 https://github.com/ethereum/hive ../hive
python3 neo.py list --hive ../hive
python3 neo.py --hive ../hive --sim hive/ethereum/eels/consume-engine --client go-ethereum --sim.limit ".*/.*eip7951.*"
python3 neo.py --hive ../hive --sim features --client go-ethereum,besu,nethermind,reth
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

The Ethereum clients start from their release binaries too. `xone-eth` is xOne on an Ethereum chain:

```bash
export NEO_GETH_BIN=~/bin/geth NEO_RETH_BIN=~/bin/reth NEO_ETHREX_BIN=~/bin/ethrex NEO_ERIGON_BIN=~/erigon/erigon
export NEO_NETHERMIND_BIN=~/nethermind/nethermind NEO_BESU_BIN=~/besu/bin/besu NEO_BESU_JAVA_HOME=~/jre25
python3 neo.py --sim 'ethereum/(engine|payloads|reorg|sync)' --client go-ethereum,xone-eth,reth,ethrex,erigon,nethermind,besu
```

Without a binary, and with `--hive DIR`, NEO takes hive's Docker definition of the same client.

## Simulators

| Simulator | What it does |
|---|---|
| `smoke` | Does the client start, answer, load its genesis and move? |
| `features/rpc` | JSON-RPC methods, and the form of every reply |
| `features/evm` | Opcodes, precompiles and system contracts, by fork |
| `features/public` | Funded transactions on public testnets. Sends nothing unless you give a key and `--set spend=yes` |
| `differential` | Clients on one chain: blocks, transactions, receipts, balances, calls, execution traces, reply fields. State proofs are checked against the state root |
| `fuzz/evm` | Random EVM programs from a seed. All clients must agree, also with NEO's own arithmetic. A difference is made as small as possible |
| `fuzz/statetest` | Random state tests inside the EVMs, without a node: thousands in a second. go-ethereum against XDPoSChain, xOne and revm. A difference becomes an official state test file |
| `txpool/invalid` | Transactions that break one rule each: all must be refused |
| `load/rpc`, `load/tx` | Response times at rising request rates; a steady stream of transactions, none of which may be lost |
| `xdpos/consensus` | Read-only XDPoS V2 rules. NEO recovers the signers of each quorum certificate itself |
| `xdpos/network` | 4 validators and followers: validators that stop, partitions 1-3 and 2-2, recovery, no lost final block |
| `xdpos/switch` | The live move from XDPoS V1 to V2 at block 900, in minutes |
| `xdpos/chaos` | Random partitions, slow links, pauses and crashes under load, from a seed that repeats them |
| `xdpos/twins` | Two nodes with one validator key: a Byzantine validator without a changed client |
| `xdpos/p2p` | A dishonest peer: wrong handshakes, broken messages, forged votes, timeouts and certificates |
| `xdpos/sync` | Clients that join late, each from one peer, in every pair |
| `xdpos/playbook` | [Test plans in JSON](docs/playbooks.md) |
| `network/assertions` | [Assertoor-style checks](docs/frameworks.md) on a running network: head moves, nodes agree, finality advances, a tx is mined, every validator proposes |
| `ethereum/engine` | Engine API: every client builds blocks, all others must accept them; bad payloads must fail |
| `ethereum/payloads` | Payloads with one wrong field and a correct hash |
| `ethereum/reorg` | Change between branches, back, and deep; what the RPC says afterwards |
| `ethereum/sync` | A client that starts late gets the chain from its peer, in every pair |
| `ethereum/rpc-compat` | Official RPC tests of execution-apis, and the OpenRPC schema |
| `ethereum/blocktest` | Official block tests through the Engine API |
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
  The exception is `state proofs fit the state root`: NEO checks the proofs itself, so that `FAIL` is about this client.

## Status

The process and endpoint drivers have been run with real clients. Docker, hive's simulators and the wider set of Ethereum
clients run in [CI](.github/workflows/ci.yml), which publishes the matrix of each run. Failures that are known stand in
`.github/known-failures.json`; only a new one turns CI red.

The [nightly run](.github/workflows/nightly.yml) holds the long tests: the official EELS tests of all forks, hive's `devp2p`,
`engine`, `sync`, `graphql` and `rpc-compat`, networks with consensus clients, and hours of fuzzing with other programs every night.

Limits that you should know:

- Slow and one-way links need the process driver. With Docker, `xdpos/chaos` leaves those faults out and says so.
- The tests of `ethereum/rpc-compat` that contain a JavaScript program are `NOT TESTED` there. The nightly run gets them from hive's simulator.
- `features/public` has not been run with a funded account.
- hive's own simulators cover devp2p on Ethereum and consensus clients. NEO's own peer-to-peer tests are for XDPoS only.
- `fuzz/statetest` tests the EVM libraries of go-ethereum and XDPoSChain in the versions of `tools/evmdiff`, or your source tree
  (`--set xdc-src=DIR`), not the binary of the client. It leaves out blobs and PREVRANDAO, and before Prague also data in the
  transaction to XDC, which has its own price for it.

## Documentation

[Command line](docs/commandline.md) · [Add a client](docs/clients.md) ·
[Write a simulator](docs/simulators.md) · [Playbooks and networks](docs/playbooks.md) ·
[Frameworks NEO learns from](docs/frameworks.md)

Run the self-tests with `python3 -m unittest discover tests`.
