"""Assertoor-style network assertions.

A plan is a JSON list of things that must stay true of a running network: the head moves,
every node agrees on it, final blocks keep coming, a sent transaction is mined, every
validator takes a turn. Each entry names one assertion from the library below and gives its
parameters. Run against a launched XDPoS network, or against a live endpoint for the
assertions that need only one node.

This is NEO's take on ethpandaops' assertoor (https://github.com/ethpandaops/assertoor),
which checks assertions on a live Ethereum devnet. Here the assertions are XDPoS-aware and
need no extra service.

Settings: plan=FILE (default: every file in plans/)  network=FILE.
"""
import json, os

from simlib import Fail, NotApplicable, NotTested, Simulation, chains, expect, num, wait_until
from simlib.eth import address, legacy_tx
from simlib.network import Network
from simlib.targets import mesh, running
from simlib.xdpos import committed

sim = Simulation()
PLAN = sim.setting("plan", "")
SINK = "0x" + "46" * 20                      # somewhere to send a test payment


def a_chain_id(nodes, committee, p):
    """Every node reports the same chain id (p.want, or whatever the first node says)."""
    want = p.get("want")
    for n in nodes:
        got = num(n.rpc("eth_chainId"))
        want = got if want is None else want
        expect(got == want, f"{n.name} is on chain {got}, not {want}")
    return f"every node on chain {want}"


def a_head_advances(nodes, committee, p):
    """Every node's head rises by at least p.by within p.seconds."""
    by, secs = p.get("by", 1), p.get("seconds", 90)
    start = {n.name: n.head() for n in nodes}
    ok = wait_until(lambda: all(n.head() >= start[n.name] + by for n in nodes), secs)
    now = {n.name: n.head() for n in nodes}
    expect(ok, f"a head did not rise by {by} in {secs}s: {start} -> {now}")
    return f"heads rose by at least {by}: {now}"


def a_nodes_agree(nodes, committee, p):
    """At the lowest common height every node has the same block hash: no split."""
    if len(nodes) < 2:
        raise NotApplicable("one node cannot disagree with itself")
    h = min(n.head() for n in nodes)
    hashes = {n.name: n.block(h)["hash"] for n in nodes}
    expect(len(set(hashes.values())) == 1, f"the nodes have different blocks at height {h}: {hashes}")
    return f"all {len(nodes)} nodes share block {h}"


def a_finality_advances(nodes, committee, p):
    """The newest final block keeps moving: liveness, not just new heads."""
    first = committed(nodes[0])
    ok = wait_until(lambda: committed(nodes[0]) > first, p.get("seconds", 120))
    expect(ok, f"no new final block in {p.get('seconds', 120)}s, still {first}")
    return f"final block {first} -> {committed(nodes[0])}"


def a_tx_included(nodes, committee, p):
    """A payment sent to the first node is mined within p.blocks blocks."""
    node = nodes[0]
    chain, me = num(node.rpc("eth_chainId")), address(chains.USER)
    nonce = num(node.rpc("eth_getTransactionCount", me, "pending"))
    raw, h = legacy_tx(chains.USER, chain, nonce, SINK, 1, gas_price=10 ** 11)
    node.rpc("eth_sendRawTransaction", raw)
    deadline = node.head() + p.get("blocks", 10)
    ok = wait_until(lambda: node.rpc("eth_getTransactionReceipt", h) or node.head() > deadline, 120)
    r = node.rpc("eth_getTransactionReceipt", h)
    expect(r, f"{h} was accepted but not mined within {p.get('blocks', 10)} blocks")
    expect(num(r["status"]) == 1, f"the transaction failed: {r}")
    return f"{h} mined in block {num(r['blockNumber'])}"


def a_validators_propose(nodes, committee, p):
    """Over the last p.blocks blocks at least a fraction p.frac of the committee proposed one."""
    if not committee:
        raise NotApplicable("no committee is known for a live endpoint")
    node, frac = nodes[0], p.get("frac", 1.0)
    top = node.head()
    miners = {node.block(n).get("miner", "").lower() for n in range(max(1, top - p.get("blocks", 20)), top + 1)}
    want = {a.lower() for a in committee}
    seen = want & {m[3:] if m.startswith("xdc") else m for m in miners} | (want & miners)
    expect(len(seen) >= frac * len(want), f"only {len(seen)} of {len(want)} validators proposed in the last {p.get('blocks', 20)} blocks")
    return f"{len(seen)} of {len(want)} validators proposed"


def a_no_deep_reorg(nodes, committee, p):
    """The block p.depth below the head does not change for p.seconds: no deep reorg."""
    node, depth, secs = nodes[0], p.get("depth", 10), p.get("seconds", 60)
    base = node.head() - depth
    if base < 1:
        raise NotApplicable(f"the chain is only {node.head()} blocks")
    was = node.block(base)["hash"]
    import time
    end = time.time() + secs
    while time.time() < end:
        now = node.block(base)["hash"]
        expect(now == was, f"block {base} changed from {was} to {now}: a reorg {depth} deep")
        time.sleep(2)
    return f"block {base} stayed {was[:12]} for {secs}s"


# name -> (function, works against a single live node)
ASSERTIONS = {
    "chain_id": (a_chain_id, True), "head_advances": (a_head_advances, True),
    "nodes_agree": (a_nodes_agree, False), "finality_advances": (a_finality_advances, True),
    "tx_included": (a_tx_included, False), "validators_propose": (a_validators_propose, False),
    "no_deep_reorg": (a_no_deep_reorg, True),
}


def load(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    bad = [a["check"] for a in doc.get("assertions", []) if a.get("check") not in ASSERTIONS]
    if bad:
        raise ValueError(f"{path}: unknown assertions {', '.join(bad)}; have {', '.join(ASSERTIONS)}")
    return doc


def plans():
    return [PLAN] if PLAN else [os.path.join("plans", x) for x in sorted(os.listdir("plans")) if x.endswith(".json")]


def run_launched(path):
    doc = load(path)
    name = doc.get("name") or os.path.basename(path)
    if not sim.wanted("assertions", name):
        return
    with suite.group(f"network, {name}", description=doc.get("description", "")) as g:
        net = Network(sim, g, 20298, doc.get("network"))
        nodes = net.vals + net.follow
        mesh(nodes)
        if not wait_until(lambda: all(n.head() >= 3 for n in nodes), 120):
            raise NotTested(f"the network did not start: {[n.head() for n in nodes]}")
        for item in doc["assertions"]:
            fn = ASSERTIONS[item["check"]][0]
            suite.check(nodes, item.get("name", item["check"]), lambda i=item, f=fn: f(nodes, net.committee, i), "assertion")


def run_live(ctype):
    with running(suite, ctype) as node:
        for path in plans():
            doc = load(path)
            for item in doc["assertions"]:
                fn, live_ok = ASSERTIONS[item["check"]]
                if not live_ok:
                    continue
                suite.check(node, f"{doc.get('name', '')}: {item.get('name', item['check'])}".strip(": "),
                            lambda i=item, f=fn: f([node], [], i), "assertion")


with sim.suite("assertions", "A checklist of things that must stay true of a running network.") as suite:
    if sim.clients("xdpos", "launch"):
        for p in plans():
            sim.each([p], run_launched)
    else:
        for c in sim.clients():
            if c.has("live"):
                run_live(c)
