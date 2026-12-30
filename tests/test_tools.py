"""Self-tests of the helpers around the simulators: plans, schemas, downloads, comparisons, payloads."""
import hashlib, io, json, os, sys, tarfile, tempfile, threading, unittest, urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from harness import compare, fixtures, view
from harness.inventory import ConfigError
from simlib import Fail, engine, forks, playbook, schema
from simlib.eth import keccak, rlp


class Playbook(unittest.TestCase):
    def test_expressions(self):
        v = lambda t, **n: playbook.value(t, n)
        self.assertEqual(v("a[1] + 2 * len(a)", a=[1, 5]), 9)
        self.assertTrue(v("1 < x <= 3 and not y", x=3, y=0))
        self.assertEqual(v("num(h) - 1", h="0x10"), 15)
        for bad in ("a.real", "__import__('os')", "(lambda: 1)()", "[x for x in a]", "len(*a)", "missing"):
            with self.assertRaises((ValueError, SyntaxError), msg=bad):
                v(bad, a=[1])

    def play(self, plan, **names):
        w = playbook.World([], 0, names)
        try:
            return w.play(plan), w
        except Exception as e:
            return e, w

    def test_control(self):
        no = {"task": "check", "that": False, "text": "no"}
        out, w = self.play({"task": "sequence", "tasks": [
            {"task": "set", "value": 2, "save": "x"},
            {"task": "concurrent", "tasks": [{"task": "set", "value": 3, "save": "y"}, {"task": "check", "that": {"$": "x == 2"}}]},
            {"task": "matrix", "as": "i", "values": [1, 2], "tasks": [{"task": "check", "that": {"$": "i <= x"}}]},
            {"task": "expect_failure", "run": no}]})
        self.assertIsInstance(out, str, out)
        self.assertEqual(w.names["y"], 3)
        out, w = self.play({"task": "sequence", "tasks": [no], "cleanup": [{"task": "set", "value": 1, "save": "clean"}]})
        self.assertIsInstance(out, Fail)
        self.assertEqual(w.names["clean"], 1)
        for plan in ({"task": "expect_failure", "run": {"task": "set", "value": 1}},
                     {"task": "sequence", "tasks": [{"task": "background", "tasks": [no]}, {"task": "set", "value": 1}]},
                     {"task": "retry", "times": 2, "pause": 0, "run": no}):
            self.assertIsInstance(self.play(plan)[0], Fail, plan)
        out, _ = self.play({"task": "sleep", "seconds": 5, "timeout": 0.05})
        self.assertIsInstance(out, playbook.Late)

    def test_mistakes(self):
        bad = playbook.problems({"task": "sequence", "tasks": [{"task": "jump"}, {"task": "sleep", "second": 1}, {"task": "matrix"}], "cleanup": [{}]})
        self.assertEqual(len(bad), 4, bad)

    def test_shipped_plans(self):
        folder = os.path.join(os.path.dirname(__file__), "..", "simulators", "xdpos", "playbook", "plans")
        for f in os.listdir(folder):
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                self.assertEqual(playbook.problems(json.load(fh)["plan"]), [], f)


class Schema(unittest.TestCase):
    DOC = {"defs": {"q": {"type": "string", "pattern": "^0x(0|[1-9a-f][0-9a-f]*)$"}},
           "methods": [{"name": "m", "result": {"name": "r", "schema": {"type": "object", "required": ["a"], "additionalProperties": False,
                        "properties": {"a": {"$ref": "#/defs/q"}, "b": {"oneOf": [{"type": "null"}, {"type": "array", "items": {"$ref": "#/defs/q"}}]}}}}}]}

    def test_errors(self):
        s = schema.results(self.DOC)["m"]
        bad = lambda v: schema.errors(v, s, self.DOC)
        self.assertEqual(bad({"a": "0x0", "b": ["0x1f"]}) + bad({"a": "0x1", "b": None}), [])
        for v, word in (({}, "missing"), ({"a": "0x01"}, "expected ^0x"), ({"a": "0x1\n"}, "expected ^0x"), ({"a": 1}, "expected string"), ({"a": "0x1", "c": 1}, "not in the spec"),
                        ({"a": "0x1", "b": ["0x01"]}, "fits none"), ([], "expected object")):
            self.assertIn(word, "".join(bad(v)), v)
        with self.assertRaises(ValueError):
            schema.errors(1, {"typo": 1}, {})


class Fixtures(unittest.TestCase):
    def archive(self, *files):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            for name, data in files:
                i = tarfile.TarInfo(name)
                if data is None:
                    i.type, i.linkname = tarfile.SYMTYPE, "/etc/passwd"
                    t.addfile(i)
                else:
                    i.size = len(data)
                    t.addfile(i, io.BytesIO(data))
        return b.getvalue()

    def test_unpack(self):
        raw = self.archive(("./f/a.json", b"{}"), ("f/b.txt", b"x"), ("f/link.json", None))
        with tempfile.TemporaryDirectory() as d:
            n = fixtures.unpack(io.BytesIO(raw), d, lambda p: p.endswith(".json"), hashlib.sha256(raw).hexdigest())
            self.assertEqual((n, os.listdir(os.path.join(d, "f"))), (1, ["a.json"]))
            with self.assertRaises(ConfigError):
                fixtures.unpack(io.BytesIO(raw), d, lambda p: True, "0" * 64)
            with self.assertRaises(ConfigError):
                fixtures.unpack(io.BytesIO(self.archive(("../out.json", b"{}"))), d, lambda p: True)
            self.assertFalse(os.path.exists(os.path.join(os.path.dirname(d), "out.json")))

    def test_half_a_download_is_not_kept(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "x")

            def broken(folder):
                open(os.path.join(folder, "half"), "w").close()
                raise ConfigError("cut")
            with self.assertRaises(ConfigError):
                fixtures.store(target, broken)
            self.assertEqual(os.listdir(d), [])


class Compare(unittest.TestCase):
    def test_classes(self):
        k = lambda c: ("s", c, "x")
        old = {k("a"): "PASS", k("b"): "FAIL", k("c"): "FAIL", k("d"): "PASS", k("e"): "PASS", k("f"): "FAIL"}
        new = {k("a"): "FAIL", k("b"): "FAIL", k("c"): "PASS", k("e"): "UNCLEAR", k("f"): "FAIL", k("g"): "ERROR"}
        known = [{"suite": "s", "check": c, "client": "x", "until": u} for c, u in (("f", "2020-01-01"), ("g", "2999-01-01"))]
        self.assertEqual(compare.compare(old, new, known, "2026-12-30"), {
            "new failure": [k("a")], "expired": [k("f")], "less sure": [k("e")], "vanished": [k("d")],
            "still failing": [k("b")], "known": [k("g")], "fixed": [k("c")]})
        bad = {k("t"): "ERROR"}                  # ran out of time: the known FAIL does not excuse that
        row = {"suite": "s", "check": "t", "client": "x", "status": "FAIL"}
        self.assertEqual(compare.compare({}, bad, [row]), {"new failure": [k("t")]})
        self.assertEqual(compare.compare({}, bad, [{**row, "status": ["FAIL", "ERROR"]}]), {"known": [k("t")]})


class Viewer(unittest.TestCase):
    def test_log_range(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.log"), "w") as f:
                f.write("0123456789")
            s = view.make_server(os.path.realpath(d), "127.0.0.1", 0)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            get = lambda q: urllib.request.urlopen(f"http://127.0.0.1:{s.server_address[1]}/results/a.log{q}").read()
            try:
                self.assertEqual([get(q) for q in ("", "?begin=2&end=5", "?begin=8", "?begin=5&end=2", "?begin=-1&end=x")],
                                 [b"0123456789", b"234", b"89", b"", b"0123456789"])
            finally:
                s.shutdown()
                s.server_close()


class Payloads(unittest.TestCase):
    def test_list_root(self):
        self.assertEqual(engine.list_root([]).hex(), "56e81f171bcc55a6ff8345e692c0f86e5b48e01b996cadc001622fb5e363b421")
        for n in (1, 2, 17, 128, 130, 300):                     # against a trie that is built one key at a time
            values = [bytes([i % 251 + 1]) * (1 + i % 40) for i in range(n)]
            self.assertEqual(engine.list_root(values), slow_root({rlp(i): v for i, v in enumerate(values)}), n)

    def test_changed(self):
        with open(os.path.join(os.path.dirname(__file__), "payload.json"), encoding="utf-8") as f:
            p = json.load(f)                                      # a Prague block that geth built
        h = p["executionPayload"]["blockHash"]
        self.assertEqual(engine.block_hash(p), h)
        self.assertNotEqual(engine.changed(p, gasUsed="0x1")["executionPayload"]["blockHash"], h)
        self.assertEqual(p["executionPayload"]["blockHash"], h)

    def test_fork_names(self):
        c = forks.config("CancunToPragueAtTime15k", 1, {"Cancun": {"target": "0x3", "max": "0x6", "baseFeeUpdateFraction": "0x32f0ed"}, "Osaka": {"target": 1, "max": 1, "baseFeeUpdateFraction": 1}})
        self.assertEqual((c["shanghaiTime"], c["cancunTime"], c["pragueTime"], "osakaTime" in c), (0, 0, 15000, False))
        self.assertEqual(c["blobSchedule"], {"cancun": {"target": 3, "max": 6, "baseFeeUpdateFraction": 3338477}})
        with self.assertRaises(ValueError):
            forks.config("Byzantium")


def slow_root(pairs):
    """A trie by the textbook: branch on every nibble, then put single children together."""
    def build(items):
        if len(items) == 1:
            path, v = items[0]
            return ["leaf", path, v]
        kids = {}
        value = b""
        for path, v in items:
            if path:
                kids.setdefault(path[0], []).append((path[1:], v))
            else:
                value = v
        if len(kids) == 1 and not value:
            (n, sub), = kids.items()
            node = build(sub)
            return ["ext", [n] + node[1], node[2]] if node[0] == "ext" else ["ext", [n], node]
        return ["branch", {n: build(s) for n, s in kids.items()}, value]

    def pack(path, leaf):
        head = [2 * leaf + 1] if len(path) % 2 else [2 * leaf, 0]
        s = "".join("%x" % x for x in head + path)
        return bytes.fromhex(s)

    def enc(n):
        if n[0] == "leaf":
            return [pack(n[1], 1), n[2]]
        if n[0] == "ext":
            return [pack(n[1], 0), ref(n[2])]
        return [ref(n[1][i]) if i in n[1] else b"" for i in range(16)] + [n[2]]

    def ref(n):
        e = enc(n)
        return e if len(rlp(e)) < 32 else keccak(rlp(e))
    return keccak(rlp(enc(build([([int(c, 16) for c in k.hex()], v) for k, v in pairs.items()]))))


if __name__ == "__main__":
    unittest.main()
