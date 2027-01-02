"""Every client serves a chain to every client that starts empty. Only the head comes from the
harness; the blocks must come from the peer.

Settings: blocks=30.
"""
from simlib import Fail, NotTested, Simulation, chains, expect, wait_until
from simlib.engine import Client
from simlib.eth import legacy_tx

sim = Simulation()
CHAIN, BLOCKS = 20271, sim.setting("blocks", 30)
FILES = {"/genesis.json": chains.ethereum_genesis(CHAIN), **chains.JWT_FILE}
ENV = {"HIVE_NETWORK_ID": str(CHAIN)}


def serve(maker):
    """One source, and one new node of each client after the other."""
    with suite.client(maker, FILES, ENV, name="source launch") as src:
        genesis = src.block(0)["hash"]
        tx, h = legacy_tx(chains.USER, CHAIN, 0, "0x" + "46" * 20, 7, gas_price=10**11)
        blocks = Client(src).chain(genesis, 1, BLOCKS, {2: [tx]})
        tip = blocks[-1]
        want = tip["executionPayload"]

        def join(ctype):
            with suite.client(ctype, FILES, ENV) as node:
                def run():
                    c = Client(node)
                    node.rpc("admin_addPeer", src.enode())
                    if not wait_until(lambda: node.rpc("admin_peers"), 30):
                        raise NotTested("the two nodes do not connect")

                    def there():
                        c.new(tip)
                        c.head(want["blockHash"], safe=want["blockHash"], final=want["blockHash"])
                        return node.block()["hash"] == want["blockHash"]
                    if not wait_until(there, 90, 2):
                        raise Fail(f"no sync from {maker.name}: block {node.head()} of {BLOCKS}, eth_syncing {node.rpc('eth_syncing')}")
                    expect(node.block()["stateRoot"] == want["stateRoot"], "other state root")
                    r = node.rpc("eth_getTransactionReceipt", h)
                    expect(r and r["status"] == "0x1", f"receipt of block 2: {r}")
                    return f"{BLOCKS} blocks from {maker.name} {maker.version}"
                suite.check(node, f"syncs from {maker.name}", run, "sync", also=[maker.arg])
        sim.each(types, join)


with sim.suite("sync", "Clients that start late, in every pair.") as suite:
    types = sim.clients("engine", "launch")
    for m in types:
        sim.each([m], serve)
