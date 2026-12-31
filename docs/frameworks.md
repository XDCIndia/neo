# The testing frameworks NEO learns from

NEO's job is to find improvements for XDC's clients by validating and comparing them the way an
outside tester would. This is the map of every client-testing framework in the Ethereum
ecosystem, what capability it brings, and how NEO covers it. The source for the ecosystem list
is the ethpandaops [testing overview](https://notes.ethereum.org/@ethpandaops/testing-overview-doc).

A capability is **in** NEO (a simulator or driver already does it), **adapted** (NEO does the same
idea in an XDPoS-aware way), **planned**, or **n/a** (a consensus-layer or Ethereum-only concern
that does not apply to an XDPoS execution network).

| Framework | Capability it brings | In NEO |
|---|---|---|
| [hive](https://github.com/ethereum/hive) | Multi-client simulator harness, Docker clients | **in** — NEO speaks hive's simulation API and runs hive's own simulators and clients with `--hive` |
| [execution-spec-tests (EEST)](https://github.com/ethereum/execution-spec-tests) | Official EL spec fixtures for every fork | **in** — `ethereum/statetest`, `ethereum/blocktest`, and hive's `eels/consume-*` in the nightly |
| [evm t8n](https://github.com/ethereum/go-ethereum/tree/master/cmd/evm) | One state transition, for filling and checking tests | **adapted** — NEO compares `eth_call` and block fields across clients instead; a t8n/statetest-binary differential is **planned** |
| [FuzzyVM](https://github.com/MariusVanDerWijden/FuzzyVM) + [goevmlab](https://github.com/holiman/goevmlab) | Differential EVM fuzzing from a shared corpus | **in** — `fuzz/evm` fuzzes every client through the RPC and shrinks a difference; an inside-EVM statetest differential is **planned** (faster) |
| [Kurtosis ethereum-package](https://github.com/kurtosis-tech/ethereum-package) | Declarative multi-client devnet | **adapted** — `simlib/network` + playbooks describe an XDPoS network in one file |
| [template-devnets](https://github.com/ethpandaops/template-devnets) / public testnets | Run against real public networks | **in** — endpoint driver + `features/public`; Apothem and mainnet are client definitions |
| [assertoor](https://github.com/ethpandaops/assertoor) | A checklist of assertions on a live network | **in** — `network/assertions`: head moves, nodes agree, finality advances, a tx is mined, every validator proposes |
| [attacknet](https://github.com/crytic/attacknet) (Chaos Mesh) | Chaos: delays, drops, restarts | **in** — `xdpos/chaos`, replayable fault schedules, a proxy on the links |
| [Twins](https://arxiv.org/abs/2004.10617) | One key on two nodes: a Byzantine validator | **in** — `xdpos/twins` |
| [Blobber](https://github.com/marioevz/blobber) | Man-in-the-middle that forges messages | **adapted** — `xdpos/p2p` is a dishonest peer that forges votes and certificates |
| [forky](https://github.com/ethpandaops/forky) | Draw and compare fork choice | **planned** — capture each XDPoS node's round/head view and diff it |
| [tracoor](https://github.com/ethpandaops/tracoor) | Collect traces and state per client | **in** — `differential` diffs `debug_traceTransaction` (opcode path and gas) across clients; a state-proof diff is **planned** |
| [snapshotter](https://github.com/ethpandaops/snapshotter) | Start from a snapshot for shadowforks | **adapted** — a separate shadow-fork tool exists; a snapshot start option is **planned** |
| mock-builder, goomy-blob | Builder API, blob spam | **n/a** — MEV/blob concerns of PoS Ethereum, not XDPoS |
| [xatu](https://github.com/ethpandaops/xatu), [dora](https://github.com/ethpandaops/dora) | Network monitoring and explorers | **n/a** — observation, not a client test (NEO publishes a matrix instead) |
| consensus-specs | CL state-transition tests | **n/a** — NEO tests the execution layer and XDPoS; CL clients run through hive |

## What NEO adds that none of the above do
- A cross-client **capability matrix** built from real nodes *and* live endpoints, with a `gaps`
  report that says what to adopt into our clients (`neo gaps`).
- The **differential** and **fuzz/evm** comparison aimed at XDPoS clients, so a divergence from a
  reference client (geth, reth, besu) becomes a concrete improvement to make.
- XDPoS **consensus** fault injection (partitions, twins, dishonest peer, playbooks) in the same
  harness as the Ethereum conformance lanes.

## Planned, in priority order
1. **State-proof differential** (tracoor): diff `eth_getProof` account and storage proofs across
   clients (the trace path and gas are already compared).
2. **Statetest differential** (FuzzyVM): fuzz state tests and compare each client's post-state root
   through its statetest binary — faster than the RPC and closer to the EVM.
3. **Fork-choice capture** (forky): record and diff each XDPoS node's round tree.
4. **Snapshot start** (snapshotter): bring a client up on real state for shadowfork tests.
