"""fuzz/statetest with a stand-in for Go, so that it needs neither Go nor a client. The real tool has its own tests in Go."""
import json, os, stat, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_neo import MockNode, grades, run_neo
from harness import inventory

GO = """#!/bin/sh
echo "$@" >> "$FAKE_LOG"
[ "$1" = build ] && [ "$3" = evmdiff ] || exit 0
printf '#!/bin/sh\\necho "$@" >> "$FAKE_LOG"\\ncat "$FAKE_REPORT"\\n' > evmdiff
chmod +x evmdiff
"""
GOOD = {"seed": 1, "cases": 100, "seconds": 1, "statuses": {"ok": 60, "fail": 40}, "differ": 0, "findings": []}
RESULT = {"root": "0xa", "logs": "0xb", "gas": 1, "status": "ok", "output": "", "error": ""}
FOUND = {"case": 7, "fork": "Prague", "fields": ["gas"], "kinds": ["create"], "file": "x.json", "results": {"geth": RESULT, "xdc": {**RESULT, "gas": 2}}}
NAME, FINDING = "state tests: geth and xdc", "geth and xdc differ: create [gas], case 7"


@unittest.skipIf(os.name == "nt", "the stand-in is a shell script")
class StateTests(unittest.TestCase):
    def play(self, report, *more, client="xdc"):
        node = MockNode()
        self.addCleanup(node.close)
        with tempfile.TemporaryDirectory() as d:
            paths = {k: os.path.join(d, k) for k in ("go", "log", "report")}
            for k, text in (("go", GO), ("log", ""), ("report", json.dumps(report))):
                with open(paths[k], "w") as f:
                    f.write(text)
            os.chmod(paths["go"], os.stat(paths["go"]).st_mode | stat.S_IXUSR)
            with mock.patch.dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], FAKE_LOG=paths["log"], FAKE_REPORT=paths["report"]):
                code, docs = run_neo("--sim", "^fuzz/statetest$", "--client", f"{client}={node.url}", *more)
            with open(paths["log"]) as f:
                return code, grades(docs), f.read()

    def test_grades(self):
        for change, want, finding, code in (({}, "PASS", None, 0), ({"differ": 9, "findings": [FOUND]}, "FAIL", "FAIL", 1), ({"differ": 1}, "UNCLEAR", None, 0),
                                            ({"statuses": {"refused": 100}}, "UNCLEAR", None, 0), ({"cases": 0}, "UNCLEAR", None, 0)):
            got = self.play({**GOOD, **change})
            self.assertEqual((got[1][NAME], got[1].get(FINDING), got[0]), (want, finding, code), change)

    def test_settings(self):
        _, _, log = self.play(GOOD, "--set", "first=7", "--set", "cases=1", "--set", "xdc-src=/src/xdc", "--sim.randomseed", "5")
        self.assertIn("mod edit -replace=github.com/XinFinOrg/XDPoSChain=/src/xdc", log)
        line = log.splitlines()[-1]
        for x in ("-seed 5 ", "-first 7 ", "-cases 1 ", "-late-eip2028 "):
            self.assertIn(x, line)
        self.assertLess(line.index("-worker geth="), line.index("-worker xdc="))      # the first one is the reference

    def test_a_source_tree_is_enough(self):
        self.assertEqual(self.play(GOOD, "--set", "xdc-src=/src/xdc", client="other")[1][NAME], "PASS")

    def test_nothing_to_compare(self):
        self.assertEqual(set(self.play(GOOD, client="other")[1].values()), {"NOT TESTED"})

    def test_only_a_local_binary_has_the_command(self):
        c = inventory.Client("xone", {"roles": ["statetest"]}, "/clients/xone")
        c.binary, c.driver = "/a b/xone", "process"
        self.assertEqual(c.meta()["statetest"][:3], ["env", "NEO_BIN=/a b/xone", "bash"])
        c.driver = "docker"
        self.assertEqual(c.meta()["statetest"], [])


if __name__ == "__main__":
    unittest.main()
