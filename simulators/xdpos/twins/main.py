"""Twins: a real Byzantine validator without a change to any client.

Two correct nodes get the same key and live in different partitions, so the key signs two
blocks and two votes in one round. The idea is from "Twins: BFT Systems Made Robust".

  one twin    the bad key is one of four, so no safety rule about the network may break. That the
              twin itself signs twice is expected: it shows that the attack happened
  two twins   more than the protocol can bear. Both halves have a quorum, so the chain MUST split.
              If the checker sees no split, the test itself is broken, and the first case proves nothing
"""
import time

from simlib import Fail, NotTested, Simulation, Unclear, chains, faults, history, wait_until
from simlib.network import Network
from simlib.targets import mesh, peer_ids

sim = Simulation()
# The leader of round 1. A side without a quorum never leaves that round, so there both twins sign.
KEYS = [chains.address(k) for k in chains.validator_keys(4)]
LEAD = KEYS.index(sorted(KEYS)[1])
X, Y, Z = (i for i in range(4) if i != LEAD)
OTHER = {"HIVE_TARGET_GAS_LIMIT": "41999000"}          # so that two blocks of the key are never the same block
OWN = ("two blocks in one round", "two votes in one round")


def run(chain_id, twins, left, right, seconds, then, judge):
    """Nodes are numbered: validators 0 to 3, the twins, then followers of all other clients, which are
    on the right side. The two sides never meet before `then`. All validators are `xdc`: a client that
    notices its own key elsewhere stops signing, which is right, but is no use as the attacker."""
    with suite.group("network launch", description=f"twins of {twins}") as g:
        net = Network(sim, g, chain_id, {"participants": [{"client": ref, "role": "validator", "count": 4}] + [{"client": c} for c in others]})
        if len(net.vals) != 4:
            raise NotTested("this simulator is for 4 validators")
        nodes = net.vals + [net.start({**net.plan[i], "client": net.plan[0]["client"], "env": OTHER}, net.keys[i]) for i in twins] + net.follow
        names = [net.label(i) for i in range(4)] + [net.label(i) + " twin" for i in twins] + [f"{n.name} (follower)" for n in net.follow]
        with history.Watcher(nodes, names) as w:
            for side in (left, right + list(range(4 + len(twins), len(nodes)))):
                mesh([nodes[i] for i in side])
            time.sleep(seconds)
            result = then(net, nodes, names, w)
        found = history.check(w.events, net.committee, net.need)
        for name, fn, category in judge(w, found, {net.committee[i] for i in twins}, result):
            suite.check(nodes, name, fn, category)


def one_twin():
    def join(net, nodes, names, w):
        mesh(nodes)
        full = lambda: all(len(peer_ids(n)) >= len(nodes) - 2 for n in nodes)          # twins may refuse each other
        honest = [n for i, n in enumerate(names) if i not in (LEAD, 4)]
        return faults.liveness(lambda: min(w.final()[n] for n in honest), full, 6, 120)

    def judge(w, found, bad_keys, live):
        def safe():
            broken = [v for v in found if v["rule"] not in OWN or not set(v["who"]) <= bad_keys]
            if broken:
                path = sim.save("twins-history.json", {"violations": found, "events": w.events})
                raise Fail("one bad key of four broke the network:\n" + "\n".join(f"{v['rule']}: {v['text']}" for v in broken[:6]) + f"\nsaved: {path}")
            twice = [v for v in found if set(v["who"]) & bad_keys]
            if not twice:
                raise NotTested(f"the twin never signed two things in one round, so nothing was tested. {w.stats()}")
            return f"the twin signed twice in {len(twice)} rounds, and the network stayed safe. {w.stats()}"

        def alive():
            if live[0] != "PASS":
                raise (Fail if live[0] == "FAIL" else NotTested)(live[1])
            return live[1]
        return [("safe with one twin", safe, "safety"), ("alive after the twin is joined again", alive, "liveness")]
    run(20281, [LEAD], [LEAD, X], [4, Y, Z], 60, join, judge)


def two_twins():
    def split_seen(net, nodes, names, w):
        return wait_until(lambda: any(v["rule"] == "final block replaced" for v in history.check(list(w.events), net.committee, net.need)), 90, 5)

    def judge(w, found, bad_keys, split):
        def control():
            if not split:
                sim.save("twins-control.json", w.events)
                raise Unclear(f"two of four keys were bad and both halves had a quorum, but no split was seen: the checker or the setup does not work. {w.stats()}")
            return f"the chain split, as it must with two bad keys, and the checker saw it: {', '.join(sorted({v['rule'] for v in found}))}. {w.stats()}"
        return [("control: two twins split the chain", control, "control")]
    run(20282, [LEAD, X], [LEAD, X, Y], [4, 5, Z], 20, split_seen, judge)


with sim.suite("xdpos-twins", "XDPoS with a validator key that signs twice.") as suite:
    names = [c.name for c in sim.clients("xdpos", "launch")]
    ref = next((c.name for c in sim.clients("xdpos", "launch") if c.base == "xdc"), None)
    others = [n for n in names if n != ref]
    if not ref:
        suite.end_test(suite.start_test("network launch"), "NOT TESTED", "needs the client `xdc` in this run")
    else:
        jobs = [two_twins] if sim.wanted("xdpos-twins", "control: two twins split the chain") else []
        jobs += [one_twin] if any(sim.wanted("xdpos-twins", n) for n in ("safe with one twin", "alive after the twin is joined again")) else []
        for job in jobs:                         # one network at a time
            sim.each([job], lambda f: f())
