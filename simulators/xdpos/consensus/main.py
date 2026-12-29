"""Read-only checks of an XDPoS V2 chain, on any node that serves the XDPoS namespace.

The certificate check does not trust the node: it recovers every signer itself.
"""
import time

from simlib import NotApplicable, NotTested, Simulation, expect, num, wait_until
from simlib.targets import running
from simlib.xdpos import Certificate, addr, committed, committee, field

sim = Simulation()


def v2_tip(node):
    b = node.block(node.head())
    if not b["extraData"].startswith("0x02"):
        raise NotApplicable("the head is not an XDPoS V2 block")
    return b


def members(node):
    masters, penalty, raw = committee(node)
    expect(masters, "the committee is empty")
    expect(len(set(masters)) == len(masters), "an address is in the committee twice")
    expect(not set(masters) & set(penalty), "a penalized address is in the committee")
    n = field(raw, "MasternodesLen")
    expect(n == len(masters), f"MasternodesLen is {n}, but the list has {len(masters)}")
    return f"{len(masters)} masternodes, {len(penalty)} penalized"


def finality(node):
    v2_tip(node)
    first, head = committed(node), node.head()
    expect(first <= head + 1, f"final block {first} is above the head {head}")
    expect(head - first <= 20, f"final block {first} is {head - first} blocks behind the head")
    # A validator that is down costs one round timeout (60 s on mainnet), sometimes two in a row.
    start = time.time()
    now = wait_until(lambda: max(0, committed(node) - first), 180)
    expect(now, f"the final block stayed at {first} for 180s")
    took = time.time() - start
    return f"final {first}, head {head}, then final {first + now}" + (f"\nfinality paused for {took:.0f}s" if took > 15 else "")


def rounds(node):
    b = v2_tip(node)
    last, seen = None, []
    for n in range(num(b["number"]), max(1, num(b["number"]) - 10), -1):
        b = node.block(n)
        if not b["extraData"].startswith("0x02"):
            break
        c = Certificate(b)
        expect(last is None or c.block_round < last, f"round {c.block_round} of block {n} is not below the next block's {last}")
        expect(c.round < c.block_round, f"block {n} of round {c.block_round} carries a certificate of round {c.round}")
        last = c.block_round
        seen.append(last)
    return f"rounds {seen[::-1]}"


def certificate(node):
    head = num(v2_tip(node)["number"])
    out = []
    for n in range(head - 1, max(1, head - 3), -1):
        b = node.block(n)
        c = Certificate(b)
        expect(c.hash == b["parentHash"] and c.number == n - 1, f"the certificate of block {n} is not for its parent")
        if not c.signatures:
            if n - 1 == 0 or not node.block(n - 1)["extraData"].startswith("0x02"):
                continue                         # the first V2 block has nothing to certify
        masters = committee(node, n - 1)[0]
        signers = c.signers()
        expect(None not in signers, f"block {n}: a signature is invalid")
        distinct = set(signers)
        expect(distinct <= set(masters), f"block {n}: signed by {sorted(distinct - set(masters))}, not in the committee")
        need = -(-2 * len(masters) // 3)
        expect(len(distinct) >= need, f"block {n}: {len(distinct)} different signers from {len(signers)} signatures, needs {need} of {len(masters)}")
        # The same signer twice must not count twice.
        expect(len(distinct) == len(signers), f"block {n}: {len(signers)} signatures come from only {len(distinct)} signers")
        out.append(f"block {n}: {len(distinct)} of {len(masters)}")
    if not out:
        raise NotTested("no certified block yet")
    return "; ".join(out)


def proposer(node):
    b = v2_tip(node)
    n = num(b["number"])
    masters = committee(node, n)[0]
    expect(addr(b["miner"]) in masters, f"block {n} was made by {b['miner']}, not in the committee")
    return b["miner"]


def test(ctype):
    with running(suite, ctype) as node:
        for name, fn in (("committee is well formed", members), ("finality follows the head", finality), ("rounds go up", rounds),
                         ("quorum certificates are signed by 2/3 of the committee", certificate), ("proposer is in the committee", proposer)):
            suite.check(node, name, lambda: fn(node))


with sim.suite("xdpos-consensus", "XDPoS V2 rules, checked from outside with read-only calls.") as suite:
    sim.each(sim.clients("xdpos"), test)
