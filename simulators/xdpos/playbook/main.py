"""Runs test plans that are JSON files. See docs/playbooks.md.

Settings: plan=FILE (default: every file in plans/)  network=FILE.
"""
import json, os

from simlib import Simulation
from simlib.network import Network
from simlib.playbook import World, problems
from simlib.targets import mesh

sim = Simulation()
ONE = sim.setting("plan", "")


def play(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    name = doc.get("name") or os.path.basename(path)
    if not sim.wanted("playbook", name):
        return
    with suite.group(f"network launch, {name}", description=doc.get("description", "")) as g:
        bad = problems(doc["plan"])
        if bad:
            raise ValueError("; ".join(bad))
        net = Network(sim, g, 20297, doc.get("network"))
        nodes = net.vals + net.follow
        mesh(nodes)
        w = World(nodes, len(net.vals), dict(doc.get("variables", {})))

        def run():
            try:
                return w.play(doc["plan"])
            except Exception as e:
                e.args = (f"{e}\n{w.text()}",)
                raise
        suite.check(nodes, name, run, "playbook")


with sim.suite("playbook", "Test plans from JSON files.") as suite:
    if sim.clients("xdpos", "launch"):
        for p in [ONE] if ONE else [os.path.join("plans", x) for x in sorted(os.listdir("plans"))]:
            sim.each([p], play)
