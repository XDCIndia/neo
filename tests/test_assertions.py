"""The network-assertion library, checked with a tiny fake node instead of a real network."""
import importlib.util, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def load_main():
    """Load only the assertion functions, without starting a Simulation (which needs the harness)."""
    path = os.path.join(ROOT, "simulators", "network", "assertions", "main.py")
    with open(path, encoding="utf-8") as f:
        src = f.read().split("\nwith sim.suite(")[0]
    for line in ("sim = Simulation()\n", 'PLAN = sim.setting("plan", "")\n'):
        src = src.replace(line, "")
    m = type(sys)("assertions_main")
    exec(compile(src, path, "exec"), m.__dict__)
    return m


class FakeNode:
    def __init__(self, name, chain=20298, heads=None, blocks=None, replies=None):
        self.name = name
        self._heads = heads or [10]
        self._i = 0
        self._blocks = blocks or {}
        self._replies = {"eth_chainId": hex(chain), **(replies or {})}

    def head(self):
        h = self._heads[min(self._i, len(self._heads) - 1)]
        self._i += 1
        return h

    def block(self, n="latest", full=False):
        return self._blocks.get(n, {"hash": "0x" + "11" * 32, "miner": "0x" + "aa" * 20, "number": hex(n if isinstance(n, int) else 0)})

    def rpc(self, method, *params):
        v = self._replies.get(method)
        return v(*params) if callable(v) else v


class Assertions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_main()

    def test_chain_id_agrees(self):
        nodes = [FakeNode("a", 20298), FakeNode("b", 20298)]
        self.assertIn("20298", self.m.a_chain_id(nodes, [], {}))

    def test_chain_id_mismatch_fails(self):
        nodes = [FakeNode("a", 20298), FakeNode("b", 777)]
        from simlib import Fail
        with self.assertRaises(Fail):
            self.m.a_chain_id(nodes, [], {"want": 20298})

    def test_nodes_agree_detects_split(self):
        from simlib import Fail
        a = FakeNode("a", heads=[20], blocks={20: {"hash": "0xaaa"}})
        b = FakeNode("b", heads=[20], blocks={20: {"hash": "0xbbb"}})
        with self.assertRaises(Fail):
            self.m.a_nodes_agree([a, b], [], {})

    def test_nodes_agree_single_node_na(self):
        from simlib import NotApplicable
        with self.assertRaises(NotApplicable):
            self.m.a_nodes_agree([FakeNode("a")], [], {})

    def test_validators_propose_missing(self):
        from simlib import Fail
        committee = ["0x" + "aa" * 20, "0x" + "bb" * 20]      # only aa proposes in the fake blocks
        node = FakeNode("a", heads=[25])
        with self.assertRaises(Fail):
            self.m.a_validators_propose([node], committee, {"blocks": 5, "frac": 1.0})

    def test_load_rejects_unknown_check(self):
        import json, tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "bad.json")
        with open(p, "w") as f:
            json.dump({"name": "x", "assertions": [{"check": "no_such_check"}]}, f)
        with self.assertRaises(ValueError):
            self.m.load(p)

    def test_healthy_plan_loads(self):
        p = os.path.join(ROOT, "simulators", "network", "assertions", "plans", "healthy.json")
        doc = self.m.load(p)
        self.assertTrue(doc["assertions"])


if __name__ == "__main__":
    unittest.main()
