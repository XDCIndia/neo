"""Runs checks.json: one JSON-RPC call each, and the shape the reply must have."""
import json, re

from simlib import Fail, NotTested, Simulation, Unclear, num
from simlib.targets import running

sim = Simulation()
with open("checks.json", encoding="utf-8") as f:
    CHECKS = json.load(f)

ADDR = r"(0x|xdc)[0-9a-fA-F]{40}"
KINDS = {
    "quantity": lambda v: isinstance(v, str) and re.fullmatch(r"0x(0|[1-9a-f][0-9a-f]*)", v),
    "data": lambda v: isinstance(v, str) and re.fullmatch(r"0x([0-9a-fA-F]{2})*", v),
    "hash": lambda v: isinstance(v, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", v),
    "address": lambda v: isinstance(v, str) and re.fullmatch(ADDR, v),
    "string": lambda v: isinstance(v, str), "bool": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list), "object": lambda v: isinstance(v, dict),
    "syncing": lambda v: v is False or isinstance(v, dict), "any": lambda v: v is not None,
}


def shape(v, want, at="result"):
    """`want` is a kind, a list with the kind of every item, or an object of kinds."""
    if isinstance(want, list):
        if not isinstance(v, list):
            raise Fail(f"{at} is not an array: {json.dumps(v)[:200]}")
        for i, x in enumerate(v[:50]):
            shape(x, want[0], f"{at}[{i}]")
    elif isinstance(want, dict):
        if not isinstance(v, dict):
            raise Fail(f"{at} is not an object: {json.dumps(v)[:200]}")
        for k, w in want.items():
            if k not in v:
                raise Fail(f"{at}.{k} is missing; got {', '.join(v)}")
            shape(v[k], w, f"{at}.{k}")
    elif not KINDS[want](v):
        raise Fail(f"{at} is not a valid {want}: {json.dumps(v)[:200]}")


def facts(node):
    """Real values from the chain, for checks that need a block or a transaction."""
    # A little behind the head, so that every backend of a public endpoint has it.
    n = max(0, node.head() - 3)
    out = {"$block": hex(n), "$blockHash": node.block(n)["hash"], "$miner": node.block(n).get("miner")}
    for i in range(n, max(-1, n - 40), -1):
        b = node.block(i)
        if b["transactions"]:
            out["$txHash"], out["$txBlock"] = b["transactions"][0], hex(i)
            break
    return out


def fill(x, known):
    if isinstance(x, list):
        return [fill(v, known) for v in x]
    if isinstance(x, dict):
        return {k: fill(v, known) for k, v in x.items()}
    if isinstance(x, str) and x.startswith("$"):
        if not known.get(x):
            raise NotTested(f"no {x[1:]} in the last 40 blocks of this chain")
        return known[x]
    return x


def run(node, c, known):
    r = node.rpc(c["method"], *fill(c.get("params", []), known))
    if r is None and not c.get("null_ok"):
        raise Unclear("the result is null")
    if r is not None:
        shape(r, c["want"])
    return json.dumps(r)[:300]


def test(ctype):
    with running(suite, ctype) as node:
        known = facts(node)
        for c in CHECKS:
            if "xdpos" in c.get("roles", []) and not ctype.has("xdpos"):
                continue
            try:
                repro = node.curl(c["method"], *fill(c.get("params", []), known))
            except NotTested:
                repro = ""
            suite.check(node, c.get("name", c["method"]), lambda: run(node, c, known), c["method"].split("_")[0], repro=repro)


with sim.suite("rpc", "JSON-RPC methods. PASS means that the method answered and the reply has the right form. "
                      "UNSUPPORTED on a public endpoint can also mean that its operator closed the method.") as suite:
    sim.each(sim.clients(), test)
