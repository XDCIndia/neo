"""Two branches from one genesis, made by two nodes that never meet, and a third node that is told
to change between them. After each change the RPC must describe the new branch only.

Settings: depth=20 (blocks in the deep reorganisation).
"""
import json

from simlib import Simulation, chains, expect, num, wait_until
from simlib.engine import Client, status
from simlib.eth import address, legacy_tx

sim = Simulation()
CHAIN, DEPTH = 20271, sim.setting("depth", 20)
TO = "0x" + "47" * 20
FILES = {"/genesis.json": chains.ethereum_genesis(CHAIN), **chains.JWT_FILE}
ENV = {"HIVE_NETWORK_ID": str(CHAIN), "HIVE_EXPECT_DEEP_REORGS": "1"}
of = lambda p: p["executionPayload"]["blockHash"]
send = lambda nonce, value: legacy_tx(chains.USER, CHAIN, nonce, TO, value, gas_price=10**11)


def branches(suite, maker):
    """Branch A: block 1 pays 1. Branch B: block 1 pays 2 with the same nonce, block 2 pays 4."""
    with suite.group("branch launch", maker.name) as g:
        a, b = (Client(g.start(maker, FILES, ENV)) for _ in "ab")
        genesis = a.node.block(0)["hash"]
        (ta, ha), (tb, hb), (tc, hc) = send(0, 1), send(0, 2), send(1, 4)
        left = a.chain(genesis, 1, DEPTH, {1: [ta]}, coinbase="0x" + "a1" * 20)
        right = b.chain(genesis, 1, DEPTH + 1, {1: [tb], 2: [tc]}, coinbase="0x" + "b1" * 20)
        return genesis, left, right, (ha, hb, hc)


def test(ctype):
    with suite.client(ctype, FILES, ENV) as node:
        c = Client(node)
        pays = lambda: num(node.rpc("eth_getBalance", TO, "latest"))
        receipt = lambda h: node.rpc("eth_getTransactionReceipt", h)

        def on(branch, n, paid, there, gone):
            """The node is at block n of `branch`, and shows nothing of the other one."""
            head = node.block()
            expect(head["hash"] == of(branch[n - 1]), f"head is {num(head['number'])} {head['hash']}, expected {n} {of(branch[n - 1])}")
            for i in {1, (n + 1) // 2, n}:
                got = node.block(i)["hash"]
                expect(got == of(branch[i - 1]), f"block {i} is {got}, expected {of(branch[i - 1])}: an old branch is still visible")
            expect(node.rpc("eth_getBlockByNumber", hex(n + 1), False) is None, f"block {n + 1} exists above the head")
            expect(pays() == paid, f"balance is {pays()}, expected {paid}")
            for h in there:
                r = wait_until(lambda: receipt(h), 5, .2)
                expect(r and r["blockHash"] in map(of, branch), f"receipt of {h}: {r and r['blockHash']}")
            for h in gone:
                expect(wait_until(lambda: receipt(h) is None, 5, .2), f"{h} is not on this branch and still has a receipt")
            logs = node.rpc("eth_getTransactionCount", address(chains.USER), "latest")
            expect(num(logs) == len(there), f"nonce is {num(logs)}, expected {len(there)}")
            return f"head {n} {head['hash']}"

        def first():
            for p in left[:3]:
                c.adopt(p)
            return on(left, 3, 1, [ha], [hb, hc])

        def side():
            for p in right[:4]:
                status(c, c.new(p), "VALID", "a block of the other branch")
            return on(left, 3, 1, [ha], [hb, hc])

        def go(branch, n, *want):
            status(c, c.head(of(branch[n - 1]))["payloadStatus"], "VALID", f"block {n} of the other branch as head")
            return on(branch, n, *want)

        def deep():
            for p in left[3:] + right[4:]:
                status(c, c.new(p), "VALID", "a block")
            go(left, DEPTH, 1, [ha], [hb, hc])
            return f"{DEPTH} blocks replaced: " + go(right, DEPTH + 1, 6, [hb, hc], [ha])

        def unknown():
            """A head whose parents are missing: SYNCING, and the old head stays. Then the parents come."""
            r = c.new(right[2])
            expect(r["status"] in ("SYNCING", "ACCEPTED"), f"a block without its parent is {r['status']}: {json.dumps(r)}")
            before = node.head()
            r = c.head(of(right[2]))["payloadStatus"]
            expect(r["status"] == "SYNCING", f"a head without its parents is {r['status']}")
            expect(node.head() == before, "the head moved to a block without parents")
            return json.dumps(r)

        def labels():
            """`safe` and `finalized` follow the consensus client."""
            tip, safe, final = right[DEPTH], right[DEPTH - 1], right[DEPTH - 3]
            status(c, c.head(of(tip), safe=of(safe), final=of(final))["payloadStatus"], "VALID", "the head")
            for name, p in (("latest", tip), ("safe", safe), ("finalized", final)):
                got = node.block(name)["hash"]
                expect(got == of(p), f"{name} is {got}, expected {of(p)}")
        for name, fn in (("head without its parents", unknown),
                         ("follows the first branch", first),
                         ("blocks of another branch do not change the head", side),
                         ("changes to a longer branch", lambda: go(right, 4, 6, [hb, hc], [ha])),
                         ("goes back to a shorter branch", lambda: go(left, 2, 1, [ha], [hb, hc])),
                         ("changes at the same height", lambda: go(right, 2, 6, [hb, hc], [ha])),
                         ("deep reorganisation", deep),
                         ("safe and finalized blocks", labels)):
            suite.check(node, name, fn, "reorg")


with sim.suite("reorg", "Chain reorganisations through the Engine API.") as suite:
    types = sim.clients("engine", "launch")
    if types:
        def go():
            global genesis, left, right, ha, hb, hc
            genesis, left, right, (ha, hb, hc) = branches(suite, types[0])
            sim.each(types, test)
        sim.each([go], lambda f: f())
