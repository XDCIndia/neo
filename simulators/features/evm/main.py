"""Runs probes.json. Every probe is an eth_call, so nothing is written to a chain.

How a client words "no such opcode" differs: XDC says `invalid opcode: CLZ`, Monad
only says `execution reverted`. So each client is first asked to run 0x0c, which no
fork defines. A probe that fails in that same way is an opcode the client lacks.
"""
import json, re

from simlib import Fail, NotTested, RPCError, Simulation, Unclear, Unsupported, num
from simlib.targets import running

sim = Simulation()
with open("probes.json", encoding="utf-8") as f:
    PROBES = json.load(f)


def undefined(node):
    """The (code, message) this client gives for an undefined opcode."""
    try:
        r = node.rpc("eth_call", {"data": "0x0c"}, "latest")
    except RPCError as e:
        if e.no_method:
            raise
        return e.code, e.message
    raise Fail(f"opcode 0x0c is not defined on any fork, but the call returned {r!r}")


def opcode(node, p, state):
    if "broken" in state:
        raise NotTested("eth_call does not work on this client: " + state["broken"])
    try:
        r = node.rpc("eth_call", {"data": p["code"]}, "latest")
    except RPCError as e:
        if e.no_method:
            raise
        same = state.get("undefined") == (e.code, e.message)
        if re.search(r"(invalid|undefined|unknown) ?opcode|opcode ?not ?found|not ?activated", e.message, re.I) or same:
            raise Unsupported(f"{e.message}" + (" (what this client says for an undefined opcode)" if same else ""))
        raise Unclear(str(e))
    if not re.fullmatch(r"0x[0-9a-f]{64}", str(r)):
        raise Fail(f"expected one 32-byte word, got {r!r}")
    want = p["expect"]
    if want == "chainId":
        want = node.rpc("eth_chainId")
    if want != "any" and int(r, 16) != num(want):
        raise Fail(f"expected {want}, got {hex(int(r, 16))}")
    return r


def call(node, tx):
    """eth_call. Once more after a timeout: geth loads its KZG setup on first use."""
    try:
        return node.rpc("eth_call", tx, "latest")
    except RPCError as e:
        if "timeout" not in e.message:
            raise
        return node.rpc("eth_call", tx, "latest")


def precompile(node, p, state):
    if "broken" in state:
        raise NotTested("eth_call does not work on this client: " + state["broken"])
    try:
        r = call(node, {"to": p["address"], "data": p["input"]})
    except RPCError as e:
        if e.no_method:
            raise
        raise (Unsupported if re.search("not (supported|activated|enabled)", e.message, re.I) else Unclear)(str(e))
    if r == "0x":
        raise Unsupported("empty output, as from an account without code")
    want = p["expect"]
    ok = len(r) == 2 + 2 * int(want[4:]) if want.startswith("len:") else r.lower() == want
    if not ok:
        raise Fail(f"expected {want}, got {r}")
    return "" if not want.startswith("len:") else "checked the length of the output only"


def contract(node, p):
    code = node.rpc("eth_getCode", p["address"], "latest")
    if code == "0x":
        raise Unsupported("no code at this address")
    return f"{len(code) // 2 - 1} bytes of code"


def test(ctype):
    with running(suite, ctype) as node:
        state = {}

        def calibrate():
            # Without a working eth_call every probe fails alike, which says nothing about opcodes.
            base = opcode(node, PROBES["opcodes"][0], {})
            state["undefined"] = undefined(node)
            return base and "error {}: {}".format(*state["undefined"])

        suite.check(node, "undefined opcode is refused", calibrate, "control")
        if "undefined" not in state:             # it failed, or --sim.limit left it out
            try:
                calibrate()
            except Exception as e:
                state["broken"] = str(e)
        for p in PROBES["opcodes"]:
            suite.check(node, p["name"], lambda: opcode(node, p, state), p["fork"], repro=node.curl("eth_call", {"data": p["code"]}, "latest"))
        for p in PROBES["precompiles"]:
            suite.check(node, p["name"], lambda: precompile(node, p, state), p["fork"],
                        repro=node.curl("eth_call", {"to": p["address"], "data": p["input"]}, "latest"))
        # On a chain that Neo started, these contracts come from our genesis, so finding them proves nothing.
        if ctype.has("live"):
            for p in PROBES["contracts"]:
                suite.check(node, p["name"], lambda: contract(node, p), p["fork"], repro=node.curl("eth_getCode", p["address"], "latest"))


with sim.suite("evm", "Opcodes, precompiles and system contracts at the current head. "
                      "PASS is a correct answer to one input, not full conformance.") as suite:
    sim.each(sim.clients(), test)
