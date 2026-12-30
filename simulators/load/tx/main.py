"""Transactions at a steady rate on a private XDPoS network of all clients in the run.

Settings: count=200  per_second=10  max_pending=200  wallets=10  network=FILE.
"""
from simlib import Fail, NotTested, Simulation, wait_until
from simlib.load import Load, judge
from simlib.network import Network
from simlib.targets import mesh

sim = Simulation()
with sim.suite("load-tx", "Every accepted transaction gets into one block, the same on all nodes.") as suite:
    def go(_):
        with suite.group("network launch") as g:
            net = Network(sim, g, 20299)
            nodes = net.vals + net.follow
            mesh(nodes)
            if not wait_until(lambda: min(n.head() for n in nodes) >= 25, 120):
                raise NotTested("the network makes no blocks")
            load = Load(nodes, net.chain_id, sim.setting("wallets", 10), sim.setting("per_second", 10.0), sim.setting("max_pending", 200), sim.setting("count", 200))
            load.fund(net.vals[-1])

            def run():
                with load:
                    if not wait_until(lambda: not load.thread.is_alive(), load.count / load.per_second * 3 + 60):
                        raise Fail(f"the chain did not keep up: {load.tally()}, waited {load.late} times for pending transactions")
                load.settle(60)
                top = max(n.head() for n in nodes)
                wait_until(lambda: min(n.head() for n in nodes) >= top, 30)
                bad = judge(load.sent, {f"{n.name}/{i}": load.places(n) for i, n in enumerate(nodes)})
                if bad:
                    raise Fail(f"{len(bad)} of {len(load.sent)} transactions: " + "\n".join(bad[:8]))
                took = sorted(t["took"] for t in load.sent.values() if "took" in t) or [0]
                return f"{load.tally()}; half of them in a block after {took[len(took) // 2]}s, the slowest after {took[-1]}s; the sender had to wait {load.late} times"
            suite.check(nodes, "no transaction lost under load", run, "load")
    if sim.clients("xdpos", "launch"):
        sim.each([1], go)
