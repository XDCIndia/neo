"""Basic health: every other simulator assumes that this one passes."""
from simlib import Fail, RPCError, Simulation, chains, expect, num, wait_until
from simlib.targets import running

sim = Simulation()


def version(node):
    v = node.rpc("web3_clientVersion")
    expect(isinstance(v, str) and v, f"web3_clientVersion returned {v!r}")
    return v


def chain_id(node):
    c, n = num(node.rpc("eth_chainId")), int(node.rpc("net_version"))
    expect(c > 0, "chain id is 0")
    return f"chain id {c}, network id {n}"


def unknown_method(node):
    try:
        r = node.rpc("neo_noSuchMethod")
    except RPCError as e:
        expect(e.code == -32601, f"error code {e.code} instead of -32601: {e.message}")
        return e.message
    raise Fail(f"an unknown method returned a result: {r!r}")


def parent_links(node):
    n = node.head()
    b = node.block(n)
    for i in range(min(5, n)):
        p = node.block(num(b["number"]) - 1)
        expect(p["hash"] == b["parentHash"], f"block {b['number']} does not link to its parent")
        b = p
    return f"head {n}"


def advancing(node, seconds=90):
    first = node.head()
    now = wait_until(lambda: max(0, node.head() - first), seconds)
    expect(now, f"head stayed at {first} for {seconds}s")
    return f"{first} -> {first + now}"


def test(ctype):
    with running(suite, ctype) as node:
        suite.check(node, "client version", lambda: version(node))
        suite.check(node, "chain id", lambda: chain_id(node))
        suite.check(node, "unknown method gives -32601", lambda: unknown_method(node))
        suite.check(node, "blocks link to parents", lambda: parent_links(node))
        if ctype.has("live") or ctype.has("xdpos"):
            suite.check(node, "head advances", lambda: advancing(node))
        if ctype.has("launch"):
            suite.check(node, "genesis is loaded", lambda: started(node, ctype))


def started(node, ctype):
    b = node.block(0)
    want = 20272 if ctype.has("xdpos") else 20271
    expect(num(node.rpc("eth_chainId")) == want, "wrong chain id")
    bal = num(node.rpc("eth_getBalance", chains.address(chains.USER), "latest"))
    expect(0 <= int(chains.RICH, 16) - bal < 10**18, f"wrong balance from the genesis allocation: {bal}")
    return b["hash"]                        # an XDPoS test chain has one small payment from this account


with sim.suite("smoke", "Basic health of every client.") as suite:
    sim.each(sim.clients(), test)
