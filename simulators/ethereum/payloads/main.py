"""Payloads that break one rule, with a block hash that is right. A client that only compares
hashes lets these through; it has to execute the block and check the header against its parent.
"""
import json

from simlib import Fail, RPCError, Simulation, chains, expect
from simlib.engine import Client, changed, qty, root
from simlib.eth import legacy_tx, test_key

sim = Simulation()
CHAIN = 20271


def cases(good, parent):
    """name -> (payload, why it is wrong). `good` holds one transaction with nonce 1."""
    e, up = good["executionPayload"], parent["executionPayload"]
    plus = lambda k, n=1: hex(qty(e[k]) + n)
    flip = lambda k: "0x" + f"{qty(e[k]) ^ 1:0{len(e[k]) - 2}x}"
    tx = lambda nonce, key=chains.USER, value=7, **k: legacy_tx(key, CHAIN, nonce, "0x" + "46" * 20, value, gas_price=10**11, **k)[0]
    return {
        "wrong state root": changed(good, stateRoot=flip("stateRoot")),
        "wrong receipts root": changed(good, receiptsRoot=flip("receiptsRoot")),
        "wrong logs bloom": changed(good, logsBloom=flip("logsBloom")),
        "gas used too high": changed(good, gasUsed=plus("gasUsed")),
        "gas used above the gas limit": changed(good, gasUsed=plus("gasLimit")),
        "gas limit jumps": changed(good, gasLimit=hex(qty(up["gasLimit"]) * 2)),
        "block number skips one": changed(good, blockNumber=plus("blockNumber")),
        "timestamp of the parent": changed(good, timestamp=up["timestamp"]),
        "timestamp before the parent": changed(good, timestamp=hex(qty(up["timestamp"]) - 1)),
        "wrong base fee": changed(good, baseFeePerGas=plus("baseFeePerGas")),
        "extra data of 33 bytes": changed(good, extraData="0x" + "00" * 33),
        "wrong blob gas used": changed(good, blobGasUsed="0x20000"),
        "wrong excess blob gas": changed(good, excessBlobGas="0x20000"),
        "transaction left out": changed(good, transactions=[]),
        "transaction twice": changed(good, transactions=e["transactions"] * 2),
        "transaction with a used nonce": changed(good, transactions=[tx(0)]),
        "transaction with a nonce that is too high": changed(good, transactions=[tx(9)]),
        "transaction of another chain": changed(good, transactions=[legacy_tx(chains.USER, CHAIN + 1, 1, "0x" + "46" * 20, 7, gas_price=10**11)[0]]),
        "transaction without money": changed(good, transactions=[tx(0, test_key("poor"))]),
        "transaction that is not RLP": changed(good, transactions=["0x00"]),
        "withdrawal pays more": changed(good, withdrawals=[{**w, "amount": plus_one(w["amount"])} for w in e["withdrawals"]]),
        "withdrawals left out": changed(good, withdrawals=[])}


def plus_one(x):
    return hex(qty(x) + 1)


def refused(c, p, parent):
    """INVALID, or an error about the parameters where the payload cannot even be decoded."""
    try:
        r = c.new(p)
    except RPCError as e:
        if e.no_method:
            raise
        expect(e.code == -32602, f"error code {e.code}, expected status INVALID or error -32602 (invalid params): {e}")
        return str(e)
    if r["status"] not in ("INVALID", "INVALID_BLOCK_HASH"):
        raise Fail(f"the payload is {r['status']}, expected INVALID\n{json.dumps(p)[:1500]}")
    if r["status"] == "INVALID_BLOCK_HASH":
        raise Fail(f"INVALID_BLOCK_HASH, but the hash is right: {r}")
    lvh = r.get("latestValidHash")
    note = "" if lvh in (None, parent) else f"; latestValidHash is {lvh}, the parent is {parent}"
    h = p["executionPayload"]["blockHash"]
    try:
        as_head = c.head(h)["payloadStatus"]["status"]
        expect(as_head != "VALID", "the refused payload can become the head")
    except RPCError as e:
        as_head = f"error {e.code}"
    return f"{r['status']}: {r.get('validationError')}{note}; as head: {as_head}"


def test(ctype):
    files = {"/genesis.json": chains.ethereum_genesis(CHAIN), **chains.JWT_FILE}
    with suite.client(ctype, files, {"HIVE_NETWORK_ID": str(CHAIN)}) as node:
        c = Client(node)
        tx = [legacy_tx(chains.USER, CHAIN, n, "0x" + "46" * 20, 7, gas_price=10**11)[0] for n in (0, 1)]
        start = node.block(0)["hash"]
        first, = c.chain(start, 1, 1, {1: tx[:1]})
        node.rpc("eth_sendRawTransaction", tx[1])
        parent = first["executionPayload"]["blockHash"]
        good = c.build(parent, 2, lambda p: tx[1] in p["executionPayload"]["transactions"])
        for name, p in cases(good, first).items():
            suite.check(node, name, lambda: refused(c, p, parent), "header" if "trans" not in name else "body")

        def child():
            bad = changed(good, stateRoot=root(1))
            c.new(bad)
            r = c.new(changed(good, parentHash=bad["executionPayload"]["blockHash"], blockNumber="0x3", timestamp=hex(qty(good["executionPayload"]["timestamp"]) + 12)))
            expect(r["status"] != "VALID", "a child of a refused payload is VALID")
            return json.dumps(r)

        def still_good():
            c.adopt(good, "the unchanged payload")
            expect(node.block()["hash"] == good["executionPayload"]["blockHash"], "the unchanged payload is not the head")
            return "the unchanged payload is VALID after all the bad ones"
        suite.check(node, "child of a bad payload", child, "header")
        suite.check(node, "the unchanged payload is still valid", still_good, "control")


with sim.suite("payloads", "Payloads with one wrong field and a correct hash.") as suite:
    sim.each(sim.clients("engine", "launch"), test)
