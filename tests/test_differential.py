"""The execution-trace comparison of the differential simulator, checked with fake nodes."""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from simlib import Fail, NotApplicable, RPCError, Unclear      # noqa: E402


def load_main():
    path = os.path.join(ROOT, "simulators", "differential", "main.py")
    with open(path, encoding="utf-8") as f:
        src = f.read().replace("sim = Simulation()\n", "").split("\ndef main()")[0]
    m = type(sys)("differential_main")
    exec(compile(src, path, "exec"), m.__dict__)
    return m


def trace(steps, failed=False, gas="0x5208", ret=""):
    return {"failed": failed, "gas": gas, "returnValue": ret,
            "structLogs": [{"op": op, "gasCost": gc, "depth": 1} for op, gc in steps]}


class FakeNode:
    def __init__(self, name, traces=None, no_debug=False):
        self.name = name
        self._traces = traces or {}
        self._no_debug = no_debug

    def block(self, n, full=False):
        return {"number": hex(n), "miner": "0x" + "aa" * 20,
                "transactions": [{"hash": "0x" + "cd" * 32, "from": "0x" + "11" * 20, "to": "0x" + "22" * 20}]}

    def rpc(self, method, *params):
        if method == "debug_traceTransaction":
            if self._no_debug:
                raise RPCError(method, {"code": -32601, "message": "the method does not exist"})
            return self._traces.get(params[0], trace([("PUSH1", 3), ("MSTORE", 12)]))


PATH = [("PUSH1", 3), ("MSTORE", 12), ("RETURN", 0)]


class Traces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_main()

    def test_identical_traces_pass(self):
        h = "0x" + "cd" * 32
        a = FakeNode("a", {h: trace(PATH)})
        b = FakeNode("b", {h: trace(PATH)})
        self.assertIn("run the same way", self.m.traces(a, b, [5]))

    def test_opcode_divergence_fails(self):
        h = "0x" + "cd" * 32
        a = FakeNode("a", {h: trace([("PUSH1", 3), ("SSTORE", 20000), ("RETURN", 0)])})
        b = FakeNode("b", {h: trace(PATH)})
        with self.assertRaises(Fail):
            self.m.traces(a, b, [5])

    def test_gas_divergence_fails(self):
        h = "0x" + "cd" * 32
        a = FakeNode("a", {h: trace([("PUSH1", 3), ("MSTORE", 99), ("RETURN", 0)])})
        b = FakeNode("b", {h: trace(PATH)})
        with self.assertRaises(Fail):
            self.m.traces(a, b, [5])

    def test_top_level_gas_divergence_fails(self):
        h = "0x" + "cd" * 32
        a = FakeNode("a", {h: trace(PATH, gas="0x5209")})
        b = FakeNode("b", {h: trace(PATH, gas="0x5208")})
        with self.assertRaises(Fail):
            self.m.traces(a, b, [5])

    def test_client_without_debug_is_na(self):
        b = FakeNode("b", {"0x" + "cd" * 32: trace(PATH)})
        a = FakeNode("a", no_debug=True)
        with self.assertRaises(NotApplicable):
            self.m.traces(a, b, [5])

    def test_reference_without_debug_is_na(self):
        a = FakeNode("a", {"0x" + "cd" * 32: trace(PATH)})
        b = FakeNode("b", no_debug=True)
        with self.assertRaises(NotApplicable):
            self.m.traces(a, b, [5])


if __name__ == "__main__":
    unittest.main()
