"""Followers that start late. Each one gets the chain from one peer only, so a client that cannot
serve the blocks of another one is found, and not hidden by the peers around it.

Settings: blocks=60 (height at which the first one joins).
"""
from simlib import Fail, NotTested, Simulation, expect, wait_until
from simlib.network import Network
from simlib.targets import mesh

sim = Simulation()
BLOCKS = sim.setting("blocks", 60)

with sim.suite("xdpos-sync", "Clients that join a running XDPoS network late.") as suite:
    def go(types):
        with suite.group("network launch") as g:
            net = Network(sim, g, 20296)
            mesh(net.vals)
            sources = {}
            for n in net.vals:
                sources.setdefault(n.name, n)
            # A client that cannot be a validator serves as a follower of the first one.
            for c in types:
                if c.name not in sources:
                    sources[c.name] = net.start({"client": c.name, "env": {}})
                    mesh([net.vals[0], sources[c.name]])
            if not wait_until(lambda: min(n.head() for n in sources.values()) >= BLOCKS, BLOCKS * 3 + 60):
                raise NotTested(f"the network is too slow: heads { {k: n.head() for k, n in sources.items()} }")
            for name, src in sources.items():
                for c in types:
                    new = net.start({"client": c.name, "env": {}})
                    mesh([src, new])

                    def run():
                        goal = src.head()
                        if not wait_until(lambda: new.head() >= goal, 90):
                            raise Fail(f"block {new.head()} of {goal} after 90s, from {name}")
                        for i in (1, goal // 2, goal):
                            expect(new.block(i)["hash"] == src.block(i)["hash"], f"block {i} differs from {name}")
                        expect(wait_until(lambda: new.head() > goal, 30), "it stops where it joined and does not follow new blocks")
                        return f"{goal} blocks from {name}, then follows"
                    suite.check(new, f"late join, blocks from {name}", run, "sync", also=[src.type.arg])
                    new.stop()
    types = sim.clients("xdpos", "launch")
    if types:
        sim.each([types], go)
