"""Random faults on a private XDPoS network, from a seed, with transactions on their way.

  safety    judged on the whole record of the run (simlib/history.py)
  liveness  judged only after all faults ended and the links are proved
  users     every accepted transaction ends up once, in the same block, on every node

Settings: runs=1, schedule=FILE (run a saved one again), shrink=no, network=FILE.
The first seed is --sim.randomseed. On a failure the schedule and the record are saved.
"""
import contextlib, json, time

from simlib import Fail, NotTested, RPCError, Simulation, TransportError, faults, history, wait_until
from simlib.load import Load, judge
from simlib.network import Network
from simlib.proxy import Link
from simlib.targets import cut, mesh, peer_ids

sim = Simulation()
RUNS, PLAN, SHRINK = sim.setting("runs", 1), sim.setting("schedule", ""), sim.setting("shrink", "no") == "yes"


class Links:
    """Every pair of validators talks through a proxy, so links can be slow, one-way or cut."""

    def __init__(self, nodes):
        self.nodes, self.link = nodes, {}
        self.urls = [n.enode() for n in nodes]
        self.ids = [u.split("//")[1].split("@")[0] for u in self.urls]
        self.real = all(n.ip.startswith("127.") for n in nodes)         # containers cannot reach our proxies
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                if self.real:
                    host, port = self.urls[j].split("@")[1].split("?")[0].rsplit(":", 1)
                    self.link[i, j] = Link((host, int(port)))
        self.dial()

    def dial(self):
        if not self.real:
            return mesh(self.nodes)
        for (i, j), l in self.link.items():
            with contextlib.suppress(RPCError, TransportError):
                self.nodes[i].rpc("admin_addPeer", f"enode://{self.ids[j]}@{l.address[0]}:{l.address[1]}?discport=0")

    def linked(self):
        with contextlib.suppress(RPCError, TransportError):
            have = [peer_ids(n) for n in self.nodes]
            return all(self.ids[j] in have[i] for i in range(len(have)) for j in range(len(have)) if i != j)
        return False

    def of(self, node):
        """(link, direction towards the node) of all its links."""
        return [(l, "in" if i == node else "out") for (i, j), l in self.link.items() if node in (i, j)]

    def close(self):
        for l in self.link.values():
            l.stop()


@contextlib.contextmanager
def fault(f, nodes, links, w):
    names = w.names
    w.add("-", "fault", fault=f)
    if f["op"] == "partition":
        side = {n: k for k, g in enumerate(f["groups"]) for n in g}
        apart = [l for (i, j), l in links.link.items() if side[i] != side[j]]
        if links.real:
            for l in apart:
                l.close()
            yield
            for l in apart:
                l.open()
        else:
            for k, g in enumerate(f["groups"][:-1]):
                cut([nodes[i] for i in g], [nodes[i] for h in f["groups"][k + 1:] for i in h])
            yield
    elif f["op"] in ("slow", "one way"):
        for l, way in links.of(f["node"]):
            l.set(**({"out": f["delay"], "back": f["delay"]} if f["op"] == "slow" else {"out" if way == "out" else "back": "stall"}))
        yield
        for l, _ in links.of(f["node"]):
            l.set()
    elif f["op"] == "pause":
        nodes[f["node"]].pause()
        yield
        nodes[f["node"]].resume()
    elif f["op"] == "crash":
        nodes[f["node"]].crash()
        yield
        w.add(names[f["node"]], "restart")
        nodes[f["node"]].start_again()
    links.dial()


def play(plan, number, coverage):
    """One run on a new network. Returns the names of the checks that failed."""
    failed = []
    with suite.group(f"network launch, seed {plan['seed']}") as g:
        net = Network(sim, g, 20290 + number % 9)
        if len(net.vals) != plan.get("nodes", 4):
            raise NotTested(f"the schedule is for {plan.get('nodes', 4)} validators, the network has {len(net.vals)}")
        nodes, names = net.vals, [net.label(i) for i in range(len(net.vals))]
        links = Links(nodes)
        faults_ = [f for f in plan["faults"] if links.real or f["op"] not in ("slow", "one way")]
        if len(faults_) < len(plan["faults"]):
            done.append(f"{len(plan['faults']) - len(faults_)} faults left out: slow links need the process driver")
        try:
            with history.Watcher(nodes, names) as w:
                low = lambda: min(w.final().values())
                if not wait_until(lambda: low() >= 5, 120):
                    raise NotTested(f"the network did not start: final blocks {w.final()}")
                load = Load(nodes, net.chain_id, seed=f"chaos {plan['seed']}")
                load.fund(nodes[-1])
                base = w.round
                with load:
                    for f in faults_:
                        wait_until(lambda: w.round >= base + f["round"], 15, .3)       # if the rounds stand still, go on
                        coverage.add(f)
                        before = low()
                        with fault(f, nodes, links, w):
                            time.sleep(f["seconds"])
                        done.append(f"round {w.round - base}: {f['op']} {f.get('groups', f.get('node'))} for {f['seconds']}s, final block {before} -> {low()}")
                    live = faults.liveness(low, links.linked, 6, 100, settle=100)
                load.settle(60 if live[0] == "PASS" else 5)
            found = history.check(w.events, net.committee, net.need)
            coverage.count(w.stats())
            text = f"\n{chr(10).join(done)}\nrun again: --sim.randomseed {plan['seed']}"

            def keep():
                return sim.save(f"chaos-{plan['seed']}.json", {**plan, "violations": found, "clients": {n.name: n.type.version for n in nodes}, "events": w.events})

            def safe():
                if found:
                    raise Fail("\n".join(f"{v['rule']}: {v['text']}" for v in found[:8]) + text + f"\nschedule and record: {keep()}")
                return f"no safety rule broken. {w.stats()}{text}"

            def alive():
                if live[0] != "PASS":
                    raise (Fail if live[0] == "FAIL" else NotTested)(live[1] + text + f"\nschedule and record: {keep()}")
                return live[1] + text

            def users():
                if live[0] != "PASS":
                    raise NotTested("the network did not recover")
                bad = judge(load.sent, {n: load.places(x) for n, x in zip(names, nodes)})
                if bad:
                    raise Fail(f"{len(bad)} of {len(load.sent)} transactions: " + "\n".join(bad[:6]) + text)
                return f"{load.tally()} of {len(load.sent)} transactions, the same on every node"
            for name, fn, kind in ((f"safe, seed {plan['seed']}", safe, "safety"), (f"alive after the faults, seed {plan['seed']}", alive, "liveness"),
                                   (f"no transaction lost, seed {plan['seed']}", users, "users")):
                if suite.check(nodes, name, fn, kind) == "FAIL":
                    failed.append(kind)
        finally:
            links.close()
    return failed


with sim.suite("xdpos-chaos", "Random faults on a private XDPoS network.") as suite:
    if PLAN:
        with open(PLAN, encoding="utf-8") as file:
            p = json.load(file)
        plans = [{k: p[k] for k in ("v", "seed", "nodes", "faults") if k in p}]
    else:
        plans = [faults.schedule(sim.seed + i) for i in range(RUNS)]
    seen, done = faults.Coverage(), []
    for i, plan in enumerate(plans if sim.clients("xdpos", "launch") else []):
        out = []
        done.clear()
        sim.each([plan], lambda p: out.extend(play(p, i, seen)))
        if out and SHRINK:
            def again(p):
                res = []
                done.clear()
                sim.each([p], lambda q: res.extend(play(q, i, seen)))
                return out[0] in res
            small = faults.shrink(plan, again, runs=8)
            print("smallest schedule:", sim.save(f"chaos-{plan['seed']}-small.json", small))
    print(seen.text())
