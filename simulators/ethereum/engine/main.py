"""The harness plays the consensus client. Every client builds blocks in turn, and all
the others must accept them and reach the same state. Then come payloads that must fail.
"""
import json

from simlib import NotTested, RPCError, Simulation, chains, expect, num, wait_until
from simlib.engine import Client, block_hash, status
from simlib.eth import legacy_tx

sim = Simulation()
CHAIN, FORK = 20271, 4                          # Prague: newPayloadV4, getPayloadV4
ZERO = "0x" + "0" * 64


def run(suite, types):
    with suite.group("client launch") as g:
        files = {"/genesis.json": chains.ethereum_genesis(CHAIN), **chains.JWT_FILE}
        all_ = [Client(g.start(t, files, {"HIVE_NETWORK_ID": str(CHAIN)})) for t in types]
        nodes = [c.node for c in all_]
        genesis = all_[0].node.block(0)["hash"]
        state = {"head": genesis, "number": 0, "nonce": 0}

        def same_genesis():
            got = {c.name: c.node.block(0)["hash"] for c in all_}
            expect(len(set(got.values())) == 1, f"different genesis blocks: {got}")
            return genesis

        def capabilities(c):
            need = [f"engine_newPayloadV{FORK}", f"engine_getPayloadV{FORK}", "engine_forkchoiceUpdatedV3"]
            have = c.call("engine_exchangeCapabilities", need)
            expect(set(need) <= set(have), f"missing: {sorted(set(need) - set(have))}")
            return f"{len(have)} methods"

        def bad_token(c):
            try:
                c.node.engine("engine_exchangeCapabilities", [], secret=b"\0" * 32)
            except Exception as e:
                expect("401" in str(e) or "403" in str(e) or isinstance(e, RPCError), f"unexpected answer: {e}")
                return str(e)[:200]
            expect(False, "a token signed with the wrong secret was accepted")

        def round_of(builder):
            to = "0x" + "46" * 20
            raw, h = legacy_tx(chains.USER, CHAIN, state["nonce"], to, 7, gas_price=10**11)
            try:
                builder.node.rpc("eth_sendRawTransaction", raw)
            except RPCError as e:
                if "known" not in e.message:         # an earlier round failed and left it in the pool
                    raise
            n = state["number"] + 1
            p = builder.build(state["head"], n, lambda p: raw in p["executionPayload"]["transactions"])
            ep = p["executionPayload"]
            expect(block_hash(p) == ep["blockHash"], f"{builder.name}: the block hash is {ep['blockHash']}, but the fields give {block_hash(p)}")
            for c in all_:
                status(c, c.new(p), "VALID", f"block {n} built by {builder.name}")
                r = c.head(ep["blockHash"])
                status(c, r["payloadStatus"], "VALID", "the new head")
                wait_until(lambda: c.node.block("latest")["hash"] == ep["blockHash"], 3, 0.1)     # the RPC of some clients follows a moment later
                b = c.node.block("latest")
                expect(b["hash"] == ep["blockHash"] and b["stateRoot"] == ep["stateRoot"], f"{c.name}: head is {b['hash']}")
                rc = wait_until(lambda: c.node.rpc("eth_getTransactionReceipt", h), 5, 0.2)
                expect(rc and num(rc["status"]) == 1, f"{c.name}: bad receipt {rc}")
            state.update(head=ep["blockHash"], number=n, nonce=state["nonce"] + 1, last=p)
            return f"block {n} {ep['blockHash']}, accepted by {len(all_)} clients"

        def last():
            if "last" not in state:
                raise NotTested("no client built a block")
            return json.loads(json.dumps(state["last"]))

        def wrong_hash(c):
            p = last()
            p["executionPayload"]["gasUsed"] = hex(num(p["executionPayload"]["gasUsed"]) + 1)     # hash no longer fits
            r = c.new(p)
            expect(r["status"] in ("INVALID", "INVALID_BLOCK_HASH"), f"a payload with a wrong hash is {r['status']}")
            return json.dumps(r)

        def unknown_parent(c):
            r = c.head("0x" + "77" * 32)
            status(c, r["payloadStatus"], "SYNCING", "an unknown head")

        def unknown_payload(c):
            try:
                r = c.call(f"engine_getPayloadV{FORK}", "0x03000000deadbeef")   # 0x03: the version byte that geth puts first
            except RPCError as e:
                expect(e.code == -38001, f"error code {e.code}, expected -38001 (unknown payload)")
                return str(e)
            expect(False, f"an unknown payload id returned {json.dumps(r)[:200]}")

        def old_attributes(c):
            last()
            attrs = {"timestamp": "0x1", "prevRandao": ZERO, "suggestedFeeRecipient": "0x" + "0" * 40, "withdrawals": [], "parentBeaconBlockRoot": ZERO}
            try:
                r = c.head(state["head"], attrs)
            except RPCError as e:
                expect(e.code == -38003, f"error code {e.code}, expected -38003 (invalid payload attributes)")
                return str(e)
            expect(False, f"a timestamp before the parent was accepted: {json.dumps(r)[:200]}")

        suite.check(nodes, "same genesis", same_genesis)
        for c in all_:
            suite.check(c.node, "capabilities", lambda: capabilities(c))
            suite.check(c.node, "refuses a wrong JWT", lambda: bad_token(c))
        for c in all_ + all_[:1]:                    # the first client builds again, on somebody else's block
            again = c is all_[0] and state["number"] > 0
            suite.check(c.node, "builds a block that all accept" + (", on another client's block" if again else ""), lambda: round_of(c))
        for c in all_:
            for name, fn in (("rejects a wrong block hash", wrong_hash), ("reports SYNCING for an unknown head", unknown_parent),
                             ("rejects an unknown payload id", unknown_payload), ("rejects a timestamp before the parent", old_attributes)):
                suite.check(c.node, name, lambda: fn(c))


with sim.suite("engine", "Engine API at Prague rules, with the harness as consensus client.") as suite:
    types = sim.clients("engine", "launch")
    if types:
        sim.each([types], lambda t: run(suite, t))
    else:
        suite.end_test(suite.start_test("client launch"), "NOT TESTED", "no client in this run has the role `engine`")
