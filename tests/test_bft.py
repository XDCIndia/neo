"""Self-tests of the consensus tools: false records, false clocks and a real proxy, but no client."""
import os, socket, sys, threading, time, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from simlib import faults, history, load, network, proxy

KEYS = ["0x" + c * 40 for c in "abcd"]
H = lambda n, fork="": "0x" + f"{n:x}{fork}".rjust(64, "0")


def block(n, rnd=None, miner=0, fork="", node="v0", signers=(0, 1, 2), parent=None, qc_round=None, t=0):
    rnd = n if rnd is None else rnd
    parent = parent or H(n - 1)
    return {"t": t or n, "node": node, "ev": "block", "n": n, "hash": H(n, fork), "parent": parent, "round": rnd, "miner": KEYS[miner],
            "qc": {"round": rnd - 1 if qc_round is None else qc_round, "n": n - 1, "hash": parent, "signers": [KEYS[i] for i in signers]}}


def final(n, fork="", node="v0", t=0):
    return {"t": t or n, "node": node, "ev": "final", "n": n, "hash": H(n, fork)}


GOOD = [block(n, miner=n % 4, node=v) for n in range(2, 12) for v in ("v0", "v1")] + [final(n, node=v) for n in range(2, 9) for v in ("v0", "v1")]


class Safety(unittest.TestCase):
    def rules(self, *more):
        return {v["rule"] for v in history.check(GOOD + list(more), KEYS)}

    def test_correct_records(self):
        self.assertEqual(self.rules(), set())
        self.assertEqual(self.rules(block(3, node="v2"), final(3, node="slow")), set())                         # a slow node, seen twice
        self.assertEqual(self.rules(block(12, 12), block(12, 14, 1, "f", qc_round=11)), set())                 # an uncommitted block that lost
        self.assertEqual(self.rules({"t": 20, "node": "v0", "ev": "restart"}, final(5)), set())                # final height after a restart
        self.assertEqual(self.rules({**block(1), "qc": {"round": 0, "n": 0, "hash": H(0), "signers": []}}), set())

    def test_each_rule_finds_its_fault_only(self):
        self.assertEqual(self.rules(final(8, "f", "v2")), {"final block replaced"})
        # Two branches that finalise different heights only: 9 was never final on the first one.
        branch = [block(7, 27, 1, "f", "v2", parent=H(6), qc_round=6), block(8, 28, 2, "f", "v2", parent=H(7, "f")), block(9, 29, 3, "f", "v2", parent=H(8, "f"))]
        self.assertEqual(self.rules(*branch, final(9, "f", "v2")), {"final block replaced"})
        self.assertEqual(self.rules(*branch), set())
        self.assertEqual(self.rules(final(10, node="v2")), set())
        self.assertEqual(self.rules(final(4)), {"final block went back"})
        self.assertEqual(self.rules({"t": 20, "node": "v0", "ev": "restart"}, final(5, "f")), {"final block replaced"})
        self.assertEqual(self.rules(block(12, 12, 1), block(12, 12, 1, "f")), {"two blocks in one round"})
        vote = lambda h, node: {"t": 1, "node": node, "ev": "vote", "round": 50, "hash": h, "signer": KEYS[3]}
        self.assertEqual(self.rules(vote(H(50), "v0"), vote(H(50, "f"), "v1")), {"two votes in one round"})
        self.assertEqual(self.rules(vote(H(50), "v0"), vote(H(50), "v1")), set())
        self.assertEqual(self.rules(block(12, signers=(0, 1))), {"bad certificate"})
        self.assertEqual(self.rules({**block(12), "parent": H(99)}), {"bad certificate"})

    def test_two_certificates_name_the_keys(self):
        got = {v["rule"]: v["who"] for v in history.check([block(12, 12, 0), block(12, 13, 1, "f", signers=(1, 2, 3), parent=H(11, "f"), qc_round=11)], KEYS)}
        self.assertEqual(got["two certificates in one round"], [KEYS[1], KEYS[2]])
        self.assertIn("two votes in one round", got)

    def test_quorum(self):
        self.assertEqual([history.quorum(n) for n in (4, 5, 6, 7, 10, 108)], [3, 4, 5, 5, 7, 73])


class Faults(unittest.TestCase):
    def test_schedules(self):
        self.assertEqual(len(faults.partitions(4)), 14)
        self.assertEqual(faults.schedule(7), faults.schedule(7))
        self.assertNotEqual(faults.schedule(7), faults.schedule(8))
        for s in range(300):
            f = faults.schedule(s)["faults"]
            own = {x["node"] for x in f if x["op"] in ("pause", "crash")}
            self.assertTrue(1 <= len(f) <= 4 and len(own) <= 1)

    def test_shrink(self):
        plan = {"v": 1, "faults": [{"op": str(i), "seconds": 25, "round": i} for i in range(5)]}
        calls = []

        def fails(p):
            calls.append(1)
            f = {x["op"]: x["seconds"] for x in p["faults"]}
            return "1" in f and "3" in f and f["3"] >= 12
        self.assertEqual([(x["op"], x["seconds"]) for x in faults.shrink(plan, fails)["faults"]], [("1", 3), ("3", 12)])
        self.assertLessEqual(len(calls), 21)

    def test_coverage(self):
        c = faults.Coverage()
        self.assertIn("0 of 14", c.text())
        c.add({"op": "partition", "groups": [[0], [1, 2, 3]]})
        self.assertIn("1 of 14 partitions tried; never tried: pause, crash", c.text())

    def live(self, final, linked=lambda t: True):
        now = [0.0]
        return faults.liveness(lambda: final(now[0]), lambda: linked(now[0]), 6, 100, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))[0]

    def test_liveness(self):
        self.assertEqual(self.live(lambda t: 10 + (6 if t >= 99 else 0)), "PASS")
        self.assertEqual(self.live(lambda t: 10), "FAIL")
        self.assertEqual(self.live(lambda t: t, lambda t: False), "NOT TESTED")
        self.assertEqual(self.live(lambda t: max(10, t - 40), lambda t: t > 45), "PASS")       # no progress before the repair is legal


class Plans(unittest.TestCase):
    def test_expand(self):
        got = network.expand({"participants": [{"client": "a"}, {"client": "xdc", "role": "validator", "count": 3}],
                              "matrix": {"client": ["b", "c"], "env": [{}, {"HIVE_X": "1"}], "role": ["validator"]}})
        self.assertEqual([p["client"] for p in got], ["xdc"] * 3 + ["b", "b", "c", "c", "a"])
        with self.assertRaises(ValueError) as e:
            network.expand({"period": 1, "speed": 2, "participants": [{"client": "a", "counts": 2}, {"role": "x"}]})
        for part in ("'speed'", "'counts'", "has no client", "role 'x'", "no validator"):
            self.assertIn(part, str(e.exception))

    def test_transactions(self):
        sent = {"0x1": {"state": "final"}, "0x2": {"state": "unknown"}, "0x3": {"state": "refused"}}
        ok = {"0x1": ("B", 1), "0x2": None, "0x3": None}
        self.assertEqual(load.judge(sent, {"a": ok, "b": dict(ok)}), [])
        self.assertEqual(load.judge(sent, {"a": {**ok, "0x2": ("C", 1)}, "b": {**ok, "0x2": ("C", 1)}}), [])
        for change, why in (({"0x1": None}, "same place"), ({"0x1": ("C", 1)}, "same place")):
            self.assertIn(why, load.judge(sent, {"a": ok, "b": {**ok, **change}})[0])
        for change, why in (({"0x1": None}, "lost it"), ({"0x3": ("B", 1)}, "was refused"), ({"0x1": ("B", 0)}, "failed")):
            self.assertIn(why, load.judge(sent, {"a": {**ok, **change}, "b": {**ok, **change}})[0])
        self.assertIn("never got", load.judge({"0x4": {"state": "pending", "wallet": 0, "nonce": 1}}, {"a": {}})[0])


class Proxy(unittest.TestCase):
    def setUp(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)

        def echo(s):
            try:
                while True:
                    d = s.recv(65536)
                    if not d:
                        return
                    s.sendall(d)
            except OSError:
                pass

        def serve():
            try:
                while True:
                    threading.Thread(target=echo, args=(self.server.accept()[0],), daemon=True).start()
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        self.link = proxy.Link(self.server.getsockname())
        self.addCleanup(self.link.stop)
        self.s = socket.create_connection(self.link.address, 5)
        self.addCleanup(self.s.close)

    def trip(self, data=b"x"):
        t, got = time.time(), b""
        self.s.sendall(data)
        while len(got) < len(data):
            d = self.s.recv(65536)
            if not d:
                raise OSError("closed")
            got += d
        self.assertEqual(got, data)
        return time.time() - t

    def test_modes(self):
        self.trip(os.urandom(300_000))
        self.assertLess(self.trip(), .3)
        self.link.set(out=.5)
        self.assertGreaterEqual(self.trip(), .5)
        before = dict(self.link.bytes)
        self.link.set(back="stall")                      # the request arrives, the answer does not
        self.s.settimeout(.6)
        self.s.sendall(b"abc")
        with self.assertRaises(OSError):
            self.s.recv(10)
        self.assertEqual((self.link.bytes["out"] - before["out"], self.link.bytes["in"] - before["in"]), (3, 0))
        self.link.set()
        self.s.settimeout(5)
        self.assertEqual(self.s.recv(10), b"abc")
        self.link.close()
        with self.assertRaises(OSError):
            self.trip()
            self.trip()


if __name__ == "__main__":
    unittest.main()
