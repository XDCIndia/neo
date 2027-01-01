"""Compares clients that are on the same chain, block by block and field by field.

The reference is --reference, else the `reference` in a client.json, else the first
client in the run that is on the same chain. No client is assumed to be right: a FAIL
means that the two differ, and a person has to find out which one is wrong.
"""
import json

from simlib import Fail, NotApplicable, RPCError, Simulation, Unclear, num
from simlib.eth import keccak, unrlp
from simlib.trie import EMPTY_CODE, EMPTY_ROOT, BadProof, prove

sim = Simulation()
HEADER = ("hash", "parentHash", "stateRoot", "transactionsRoot", "receiptsRoot", "logsBloom", "gasUsed", "gasLimit",
          "timestamp", "extraData", "miner", "difficulty", "nonce", "mixHash", "baseFeePerGas", "size")
RECEIPT = ("transactionHash", "status", "gasUsed", "cumulativeGasUsed", "contractAddress", "logsBloom", "effectiveGasPrice", "type")
TX = ("hash", "nonce", "from", "to", "value", "gas", "input", "type", "v", "r", "s")


def norm(v):
    """XDC may write addresses with an xdc prefix. That is not a difference in data."""
    if isinstance(v, str):
        v = v.lower()
        return "0x" + v[3:] if v.startswith("xdc") and len(v) == 43 else v
    return v


def compare(a, b, keys, where):
    diff = {k: [a.get(k), b.get(k)] for k in keys if k in a and k in b and norm(a[k]) != norm(b[k])}
    if diff:
        raise Fail(f"{where}: [this client, reference] {json.dumps(diff)[:1500]}")


def sample(node, ref):
    """Settled blocks near the head, and a few old ones."""
    top = max(0, min(node.head(), ref.head()) - 10)
    return sorted({top, max(0, top - 1), max(0, top - 2), max(0, top - 900), top // 2, min(1, top), 0}, reverse=True)


def headers(node, ref, blocks):
    for n in blocks:
        compare(node.block(n), ref.block(n), HEADER, f"block {n}")
    return f"blocks {blocks}"


def recent_with_tx(node, blocks):
    for n in range(blocks[0], max(-1, blocks[0] - 60), -1):
        b = node.block(n, True)
        if b["transactions"]:
            return n, b
    raise Unclear("no transactions in the last 60 blocks")


def transactions(node, ref, blocks):
    n, b = recent_with_tx(ref, blocks)
    mine = node.block(n, True)["transactions"]
    if len(mine) != len(b["transactions"]):
        raise Fail(f"block {n}: {len(mine)} transactions, reference {len(b['transactions'])}")
    for x, y in zip(mine, b["transactions"]):
        compare(x, y, TX, f"block {n} tx {y['hash']}")
    return f"block {n}: {len(mine)} transactions"


def receipts(node, ref, blocks):
    n, b = recent_with_tx(ref, blocks)
    for t in b["transactions"][:15]:
        x, y = (z.rpc("eth_getTransactionReceipt", t["hash"]) for z in (node, ref))
        if x is None or y is None:
            raise (Fail if y else Unclear)(f"block {n}: no receipt of {t['hash']}")
        compare(x, y, RECEIPT, f"receipt of {t['hash']}")
        if [(norm(l["address"]), l["topics"], l["data"]) for l in x["logs"]] != [(norm(l["address"]), l["topics"], l["data"]) for l in y["logs"]]:
            raise Fail(f"logs of {t['hash']} differ")
    return f"block {n}: {min(15, len(b['transactions']))} receipts"


def balances(node, ref, blocks):
    n, b = recent_with_tx(ref, blocks)
    who = {b["miner"], *(t["from"] for t in b["transactions"][:5]), *(t["to"] for t in b["transactions"][:5] if t["to"])}
    for a in sorted(who):
        x, y = (z.rpc("eth_getBalance", a, hex(n)) for z in (node, ref))
        if num(x) != num(y):
            raise Fail(f"balance of {a} at block {n}: {x}, reference {y}")
    return f"{len(who)} accounts at block {n}"


def calls(node, ref, blocks):
    """Answers that are plain values: the same question has one right answer."""
    n, b = recent_with_tx(ref, blocks)
    at, h, first = hex(n), b["hash"], b["transactions"][0]
    who = [t["to"] for t in b["transactions"][:5] if t["to"]] or [first["from"]]
    asks = [("eth_getBlockTransactionCountByNumber", at), ("eth_getBlockTransactionCountByHash", h),
            ("eth_getLogs", {"blockHash": h}), ("eth_getTransactionByBlockNumberAndIndex", at, "0x0"),
            ("eth_getTransactionCount", first["from"], at)]
    for a in who:
        asks += [("eth_getCode", a, at), ("eth_getStorageAt", a, "0x0", at), ("eth_getTransactionCount", a, at)]
        asks += [("eth_call", {"to": a, "data": "0x18160ddd"}, at)]          # totalSupply(); an error is an answer too
    bad, same, skipped = [], 0, set()

    def ask(z, method, params):
        try:
            return z.rpc(method, *params)
        except RPCError as e:
            if e.no_method:
                raise
            return "error"                                   # texts differ, and that is allowed
    for method, *params in asks:
        try:
            x, y = ask(node, method, params), ask(ref, method, params)
        except RPCError:
            skipped.add(method)
            continue
        if isinstance(x, dict) and isinstance(y, dict):
            x, y = ({k: norm(z.get(k)) for k in TX if k in x and k in y} for z in (x, y))
        elif isinstance(x, list) and isinstance(y, list):
            x, y = ([[norm(l["address"]), l["topics"], l["data"], num(l["logIndex"])] for l in z] for z in (x, y))
        if norm(x) != norm(y):
            bad.append(f"{method}{json.dumps(params)}: {json.dumps(x)[:200]}, reference {json.dumps(y)[:200]}")
        else:
            same += 1
    if bad:
        raise Fail(f"{len(bad)} of {len(asks)} answers differ at block {n}\n" + "\n".join(bad[:8]))
    if not same:
        raise Unclear(f"no call works on both clients: {', '.join(sorted(skipped))}")
    return f"{same} answers at block {n} are the same" + (f"; not on both: {', '.join(sorted(skipped))}" if skipped else "")


# ---- state proofs. The state root of the block decides who is right, so this check can blame a client

NOBODY = "0x" + keccak(b"neo: an account that does not exist")[:20].hex()
SLOTS = ["0x" + f"{i:064x}" for i in range(4)]


def unhex(v):
    v = norm(v)[2:]
    return bytes.fromhex("0" * (len(v) % 2) + v)


def check_proof(reply, root, who):
    """Raise Fail if the proof does not fit the state root, or the reply says more than it proves.
    Returns (account exists, slots with a value)."""
    def proven(top, key, proof, what):
        try:
            v = prove(top, key, [unhex(x) for x in proof])
            return None if v is None else unrlp(v)
        except (BadProof, ValueError, IndexError) as e:
            raise Fail(f"{what} of {who}: {e}")

    account = proven(root, unhex(who), reply["accountProof"], "the account proof")
    if account is not None and not (isinstance(account, list) and len(account) == 4):
        raise Fail(f"the account proof of {who} ends in something that is no account")
    nonce, balance, storage, code = account or (b"", b"", EMPTY_ROOT, EMPTY_CODE)
    said = num(reply["nonce"]), num(reply["balance"]), unhex(reply["storageHash"]), unhex(reply["codeHash"])
    true = int.from_bytes(nonce, "big"), int.from_bytes(balance, "big"), storage, code
    for name, x, y in zip(("nonce", "balance", "storageHash", "codeHash"), said, true):
        if x != y and not (account is None and name.endswith("Hash") and not any(x)):   # 0x0 for no account is usual
            raise Fail(f"{name} of {who}: the reply says {x.hex() if isinstance(x, bytes) else x}, "
                       f"its own proof says {y.hex() if isinstance(y, bytes) else y}")
    full = 0
    for slot in reply["storageProof"]:
        v = proven(storage, num(slot["key"]).to_bytes(32, "big"), slot["proof"], f"the proof of slot {slot['key']}")
        if num(slot["value"]) != int.from_bytes(v or b"", "big"):
            raise Fail(f"slot {slot['key']} of {who}: the reply says {slot['value']}, its own proof says 0x{(v or b'').hex()}")
        full += v is not None
    return account is not None, full


def proofs(node, ref, blocks):
    n, b = recent_with_tx(ref, blocks)
    root = unhex(b["stateRoot"])
    who = [b["miner"], *(t["to"] for t in b["transactions"][:6] if t["to"]), b["transactions"][0]["from"], NOBODY]
    there = slots = 0
    for a in dict.fromkeys(norm(x) for x in who):
        try:
            reply = node.rpc("eth_getProof", a, SLOTS, hex(n))
        except RPCError as e:
            if e.no_method:
                raise
            raise Unclear(f"no proof of {a} at block {n}: {e}")      # often: the state of this block is gone
        if len(reply["storageProof"]) != len(SLOTS):
            raise Fail(f"{len(SLOTS)} slots of {a} asked, {len(reply['storageProof'])} proofs given")
        if [num(s["key"]) for s in reply["storageProof"]] != [num(s) for s in SLOTS]:
            raise Fail(f"the storage proofs of {a} are for other slots: {[s['key'] for s in reply['storageProof']]}")
        found, full = check_proof(reply, root, a)
        there, slots = there + found, slots + full
    if not there:
        raise Unclear(f"none of the accounts of block {n} is in its state")
    return f"block {n}: {there} accounts and {slots} filled slots are proven by the state root; a missing account is proven missing"


# ---- execution traces (the tracoor / goevmlab idea: the same transaction must run the same way)

TRACE_CFG = {"disableMemory": True, "disableStorage": True, "disableStack": True, "enableReturnData": True}


def steps(reply):
    """The execution path as (opcode, gas cost, depth) per step. Memory, stack and storage are
    left out: clients format them differently, but the path and its gas must agree."""
    return [(l.get("op"), num(l.get("gasCost", 0)), l.get("depth")) for l in reply.get("structLogs") or []]


def traces(node, ref, blocks):
    n, b = recent_with_tx(ref, blocks)
    done = 0
    for t in b["transactions"][:5]:
        h = t["hash"]
        try:
            y = ref.rpc("debug_traceTransaction", h, TRACE_CFG)
        except RPCError as e:
            if e.no_method:
                raise NotApplicable("the reference has no debug_traceTransaction")
            raise Unclear(f"the reference cannot trace {h}: {e}")
        try:
            x = node.rpc("debug_traceTransaction", h, TRACE_CFG)
        except RPCError as e:
            if e.no_method:
                raise NotApplicable("this client has no debug_traceTransaction")
            raise Fail(f"this client cannot trace {h}, but the reference can: {e}")
        top = {k: [x.get(k), y.get(k)] for k in ("failed", "gas", "returnValue") if norm(x.get(k)) != norm(y.get(k))}
        if top:
            raise Fail(f"the trace of {h} differs: [this client, reference] {json.dumps(top)[:400]}")
        xs, ys = steps(x), steps(y)
        if xs != ys:
            i = next((j for j in range(min(len(xs), len(ys))) if xs[j] != ys[j]), min(len(xs), len(ys)))
            raise Fail(f"the trace of {h} runs differently: {len(xs)} steps and {len(ys)}; first at step {i}: "
                       f"{xs[i] if i < len(xs) else 'end'} vs {ys[i] if i < len(ys) else 'end'}")
        done += 1
    if not done:
        raise Unclear("no transaction to trace")
    return f"block {n}: {done} transaction traces run the same way"


# ---- reply shapes

def kind(v):
    return ("null" if v is None else "bool" if isinstance(v, bool) else "number" if isinstance(v, (int, float)) else
            "hex" if isinstance(v, str) and v.startswith("0x") else "string" if isinstance(v, str) else type(v).__name__)


def shape_diff(a, b, at=""):
    """Fields that the reference has and this client lacks, or gives in another type."""
    if a is None or b is None:
        return [], []
    if kind(a) != kind(b):
        # an empty map and an empty list both only say "nothing"
        return ([] if a in ([], {}) and b in ([], {}) else [f"{at or 'result'} is {kind(a)}, reference {kind(b)}"]), []
    if isinstance(b, dict):
        if b and all(k[:1].isdigit() or k.startswith("0x") for k in b):
            return [], []                         # keyed by data (addresses, rounds), not by name
        bad = [f"{at}.{k} is missing".lstrip(".") for k in b if k not in a]
        extra = [f"{at}.{k}".lstrip(".") for k in a if k not in b]
        for k in b:
            if k in a:
                x, y = shape_diff(a[k], b[k], f"{at}.{k}".lstrip("."))
                bad, extra = bad + x, extra + y
        return bad, extra
    if isinstance(b, list) and a and b:
        return shape_diff(a[0], b[0], at + "[0]")
    return [], []


SHAPES = [("eth_getBlockByNumber", lambda n, t: [n, False]), ("eth_getTransactionByHash", lambda n, t: [t]),
          ("eth_getTransactionReceipt", lambda n, t: [t]), ("eth_feeHistory", lambda n, t: ["0x2", n, [50]]),
          ("eth_getProof", lambda n, t: ["0x" + "0" * 40, [], "latest"])]
XDPOS = [("XDPoS_getMasternodesByNumber", lambda n, t: [n]), ("XDPoS_getV2BlockByNumber", lambda n, t: [n]),
         ("XDPoS_getLatestPoolStatus", lambda n, t: []), ("XDPoS_networkInformation", lambda n, t: []),
         ("XDPoS_getMissedRoundsInEpochByBlockNum", lambda n, t: [n]), ("XDPoS_getSigners", lambda n, t: ["latest"])]


def shapes(node, ref, method, params):
    try:
        want = ref.rpc(method, *params)
    except RPCError as e:
        raise NotApplicable(f"the reference does not answer this call: {e}")
    try:
        got = node.rpc(method, *params)
    except RPCError as e:
        if e.no_method:
            raise
        raise Fail(f"{e}. The reference answers: {json.dumps(want)[:300]}")
    bad, extra = shape_diff(got, want)
    note = f"\nfields that only this client has: {', '.join(extra)}" if extra else ""
    if bad:
        raise Fail(f"{len(bad)} differences: {'; '.join(bad)}{note}\nthis client: {json.dumps(got)[:500]}\nreference:   {json.dumps(want)[:500]}")
    return "same fields and types" + note


def pair(suite, node, ref, xdpos):
    blocks = sample(node, ref)
    for name, fn in (("block headers match", headers), ("transactions match", transactions),
                     ("receipts and logs match", receipts), ("balances match", balances), ("other calls match", calls),
                     ("state proofs fit the state root", proofs),
                     ("execution traces match", traces)):
        suite.check(node, name, lambda: fn(node, ref, blocks), "data", f"Compared with {ref.name}.", also=[ref.type.arg])
    n, tx = hex(blocks[0]), None
    try:
        tx = recent_with_tx(ref, blocks)[1]["transactions"][0]["hash"]
    except Unclear:
        pass
    for method, make in SHAPES + (XDPOS if xdpos else []):
        params = make(n, tx)
        if None in params:
            continue
        suite.check(node, f"{method} reply fields", lambda: shapes(node, ref, method, params), "shape",
                    f"Compared with {ref.name}.", repro=node.curl(method, *params), also=[ref.type.arg])


def main():
    with sim.suite("differential", "Data and reply shapes, compared between clients on one chain.") as suite:
        with suite.group("client launch") as g:
            nodes = [g.start(c) for c in sim.clients("live")]
            chain = {}
            for n in nodes:
                chain[n.name] = (num(n.rpc("eth_chainId")), n.block(0)["hash"])
            by_name = {n.name: n for n in nodes}

            def one(node):
                want = node.type.reference or sim.reference
                same = [n for n in nodes if chain[n.name] == chain[node.name]]
                ref = by_name.get(want) if want in by_name and chain[want] == chain[node.name] else same[0]
                if ref is node:
                    if len(same) > 1:
                        return                    # it is the reference of the others
                    suite.check(node, "block headers match", lambda: na(node), "data")
                    return
                pair(suite, node, ref, node.type.has("xdpos") and ref.type.has("xdpos"))

            def na(node):
                raise NotApplicable(f"no other client in this run is on chain {chain[node.name][0]}")

            sim.each(nodes, one)


main()
