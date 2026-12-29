"""Self-tests. They use a mock node, so they need no client and no network."""
import json, os, sys, tempfile, threading, unittest, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import simlib
from harness import api, cli, drivers, genesis, inventory, report, status, view
from simlib import chains, eth


class MockNode:
    """A tiny JSON-RPC server. `replies` maps a method to a result, an exception or a function."""

    def __init__(self, **replies):
        node = self
        self.replies = {"eth_chainId": "0x1", "web3_clientVersion": "Mock/v1", **replies}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["content-length"])))
                r = node.replies.get(q["method"], {"code": -32601, "message": "method not found"})
                r = r(*q["params"]) if callable(r) else r
                key = "error" if isinstance(r, dict) and "code" in r else "result"
                data = json.dumps({"jsonrpc": "2.0", "id": q["id"], key: r}).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def run_neo(*args):
    with tempfile.TemporaryDirectory() as d, open(os.devnull, "w") as null, mock.patch("sys.stdout", null), mock.patch("sys.stderr", null):
        code = cli.main([*args, "--results-root", os.path.join(d, "logs")])
        return code, [doc for _, doc in report.load(os.path.join(d, "logs"))]


def grades(docs):
    return {t["displayName"]: t["summaryResult"]["status"] for d in docs for t in d["testCases"].values()}


class Crypto(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(eth.keccak(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(eth.address(1), "0x7e5f4552091a69125d5dfcb7b8c2659029395bdf")
        raw, h = eth.legacy_tx(int("46" * 32, 16), 1, 9, "0x" + "35" * 20, 10**18, 21000, 20 * 10**9)   # the example in EIP-155
        self.assertEqual(h, "0x33469b22e9f636356c4160a87eb19df52b7412e8eac32a4a55ffe88ea8350788")

    def test_recover_and_rlp(self):
        key, d = eth.test_key("t"), eth.keccak(b"x")
        odd, r, s = eth.sign(d, key)
        self.assertEqual(eth.recover(d, eth.word(r) + eth.word(s) + bytes([odd])), eth.address(key))
        self.assertIsNone(eth.recover(d, bytes(65)))
        x = [b"a", [b"", b"b" * 60], [b"\x80"] * 70]
        self.assertEqual(eth.unrlp(eth.rlp(x)), x)
        with self.assertRaises(ValueError):
            eth.unrlp(eth.rlp(x) + b"\0")


class Pieces(unittest.TestCase):
    def test_form_is_byte_exact(self):
        data = bytes(range(256)) + b"\r\n--x\r\n\n"
        body = (b'--b\r\nContent-Disposition: form-data; name="config"\r\n\r\n{"client":"c"}\n\r\n'
                b'--b\r\nContent-Disposition: form-data; name="/chain.rlp"; filename="c"\r\nContent-Type: x\r\n\r\n' + data + b"\r\n--b--\r\n")
        config, files = api.parse_form("multipart/form-data; boundary=b", body)
        self.assertEqual((config, files), ({"client": "c"}, {"/chain.rlp": data}))

    def test_genesis(self):
        g = json.loads(genesis.translate(b'{"alloc":{}}', {"HIVE_CHAIN_ID": "7", "HIVE_FORK_SPURIOUS": "3", "HIVE_CANCUN_TIMESTAMP": "0"}))
        self.assertEqual((g["config"]["chainId"], g["config"]["eip155Block"], g["config"]["cancunTime"]), (7, 3, 0))
        self.assertEqual(g["config"]["blobSchedule"]["cancun"]["max"], 6)
        self.assertEqual(g["config"]["terminalTotalDifficulty"], 2**63 - 1)
        x = json.loads(genesis.translate(json.dumps(chains.xdpos_genesis([1])).encode(), {}, {"config.XDPoS": {"new": 1, "epoch": 5}, "config.nope": {"a": 1}}))
        self.assertEqual((x["config"]["XDPoS"]["new"], x["config"]["XDPoS"]["epoch"]), (1, 900))
        self.assertNotIn("terminalTotalDifficulty", x["config"])

    def test_scripts_stay_in_the_client_folder(self):
        self.assertEqual(drivers.script_name(["/hive-bin/enode.sh"]), "enode.sh")
        for bad in ("../start.sh", "/etc/passwd", ".hidden", "/hive-bin/../x", ""):
            with self.assertRaises(drivers.LaunchError):
                drivers.script_name([bad])

    def test_keys_in_urls_are_hidden(self):
        self.assertEqual(simlib.public_url("https://u:p@h.io/v3/KEY?x=KEY"), "https://h.io/<hidden>")
        self.assertEqual(simlib.public_url("http://127.0.0.1:8545"), "http://127.0.0.1:8545")

    def test_hive_results_have_a_grade(self):
        self.assertEqual([status.of(r) for r in ({"pass": True}, {"pass": False}, {"pass": False, "timeout": True}, {})], ["PASS", "FAIL", "ERROR", "FAIL"])

    def test_every_definition_loads(self):
        for n in inventory.client_names():
            c = inventory.load_client(n)
            self.assertTrue(c.rpc or os.path.isfile(os.path.join(c.dir, "start.sh")), n)
        self.assertTrue(all(s.description for s in inventory.simulators()))

    @unittest.skipIf(os.name == "nt", "the process driver needs a Unix system")
    def test_cleanup_stops_a_client_that_is_still_starting(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "start.sh"), "w") as f:
                f.write("sleep 300 & sleep 300\n")
            c = inventory.Client("slow", {"binary": "sleep"}, d)
            c.binary = "sleep"
            p = drivers.ProcessDriver(os.path.join(d, "nodes"))
            t = threading.Thread(target=lambda: self.assertRaises(drivers.LaunchError, p.start, c, {}, {}, [], os.path.join(d, "log"), 60))
            t.start()
            while not p.nodes:
                pass
            p.cleanup()
            t.join(10)
            self.assertFalse(t.is_alive() or p.nodes[0].alive())

    def test_docker_commands(self):
        """The driver against a fake `docker`. This does not replace a run on a Docker host."""
        calls = []

        def fake(*a, **k):
            calls.append(a)
            out = {"create": b"c" * 64 + b"\n", "port": b"127.0.0.1:4000\n", "inspect": b'{"bridge":{"IPAddress":"172.17.0.2"}}'}
            return mock.Mock(stdout=out.get(a[0], b""), returncode=0)
        c = inventory.load_client("go-ethereum")
        c.image = "img"
        with mock.patch.object(drivers, "docker", fake), mock.patch.object(drivers.subprocess, "Popen"), tempfile.TemporaryDirectory() as d:
            n = drivers.DockerDriver("r").start(c, {"HIVE_CHECK_LIVE_PORT": "0"}, {"/genesis.json": b"{}"}, [], os.path.join(d, "l"), 5)
        self.assertEqual((n.ip, n.rpc), ("172.17.0.2", "http://127.0.0.1:4000"))
        self.assertEqual([a[0] for a in calls][:3], ["create", "cp", "start"])


class Runs(unittest.TestCase):
    """Whole runs: the command line, the API, a simulator process and a mock node."""

    def node(self, **replies):
        n = MockNode(**replies)
        self.addCleanup(n.close)
        return n

    def evm(self, only, **replies):
        n = self.node(**replies)
        code, docs = run_neo("--sim", "features/evm", "--client", "m=" + n.url, "--sim.limit", f"evm/^{only}$")
        return code, grades(docs).get(only)

    ONE = "0x" + "0" * 63 + "1"
    REVERT = {"code": 3, "message": "execution reverted"}

    def test_opcode_grades(self):
        base = "0x600160005260206000f3"
        good = lambda other: lambda tx, *_: self.ONE if tx.get("data") == base else other if tx.get("data") != "0x0c" else self.REVERT
        self.assertEqual(self.evm("PUSH0", eth_call=good(self.ONE)), (0, "PASS"))
        self.assertEqual(self.evm("PUSH0", eth_call=good("0x" + "0" * 63 + "2")), (1, "FAIL"))
        self.assertEqual(self.evm("PUSH0", eth_call=good({"code": -32000, "message": "invalid opcode: PUSH0"})), (0, "UNSUPPORTED"))
        # Monad words a missing opcode as a plain revert.
        self.assertEqual(self.evm("PUSH0", eth_call=good(self.REVERT)), (0, "UNSUPPORTED"))
        self.assertEqual(self.evm("PUSH0", eth_call=good({"code": -32000, "message": "busy"})), (0, "UNCLEAR"))

    def test_broken_eth_call_is_not_a_missing_opcode(self):
        self.assertEqual(self.evm("PUSH0", eth_call={"code": -32000, "message": "recovery failed"}), (0, "NOT TESTED"))

    def test_rpc_reply_shape(self):
        block = {"hash": "0x" + "1" * 64, "transactions": [], "miner": "0x" + "0" * 40}
        for reply, want in (("0x5", "PASS"), ("0x05", "FAIL"), (5, "FAIL"), (None, "UNCLEAR"), ({"code": -32601, "message": "x"}, "UNSUPPORTED")):
            n = self.node(eth_blockNumber="0x0", eth_getBlockByNumber=block, eth_gasPrice=reply)
            _, docs = run_neo("--sim", "features/rpc", "--client", "m=" + n.url, "--sim.limit", "/^eth_gasPrice$")
            self.assertEqual(grades(docs)["eth_gasPrice"], want, reply)

    def pair(self, **change):
        b = {"number": "0x0", "hash": "0x" + "1" * 64, "stateRoot": "0x" + "2" * 64, "transactions": []}
        nodes = [self.node(eth_blockNumber="0x0", eth_getBlockByNumber=x) for x in (b, {**b, **change})]
        return run_neo("--sim", "differential", "--client", ",".join(f"{k}={n.url}" for k, n in zip("ab", nodes)), "--sim.limit", "/headers")

    def test_differential(self):
        self.assertEqual(self.pair()[0], 0)
        code, docs = self.pair(stateRoot="0x" + "3" * 64)
        self.assertEqual((code, grades(docs)["block headers match"]), (1, "FAIL"))

    def test_nothing_ran_is_not_success(self):
        n = self.node()
        self.assertEqual(run_neo("--sim", "smoke", "--client", "m=" + n.url, "--sim.limit", "nomatch")[0], 1)
        self.assertEqual(run_neo("--sim", "smoke", "--client", "m=http://127.0.0.1:9")[0], 2)

    def test_crashed_simulator(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "main.py"), "w") as f:
                f.write("import os\nfrom simlib import Simulation\ns = Simulation()\nwith s.suite('x') as x:\n    x.start_test('open')\n    os._exit(3)\n")
            sim = inventory.Simulator("crash", d)
            sim.spec = {"run": ["python3", "main.py"]}
            n = self.node()
            with mock.patch.object(inventory, "simulators", lambda *a: [sim]):
                code, docs = run_neo("--sim", "crash", "--client", "m=" + n.url)
        self.assertEqual(code, 1)
        res = docs[0]["testCases"].popitem()[1]["summaryResult"]
        self.assertEqual((res["status"], "code 3" in res["details"]), ("ERROR", True))

    def test_viewer(self):
        with tempfile.TemporaryDirectory() as d:
            logs = os.path.realpath(os.path.join(d, "logs"))
            os.mkdir(logs)
            for path, text in ((os.path.join(d, "secret.json"), "{}"), (os.path.join(logs, "1-a.json"), json.dumps(
                    {"name": "s", "clientVersions": {"c": "v"}, "testCases": {"1": {"name": "t (c)", "summaryResult": {"pass": True}, "clientInfo": {"i": {"name": "c"}}}}}))):
                with open(path, "w") as f:
                    f.write(text)
            server = view.make_server(logs, "127.0.0.1", 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_address[1]}"
            get = lambda p: urllib.request.urlopen(base + p).read()
            self.assertEqual(json.loads(get("/api/runs"))[0]["tally"], {"PASS": 1})
            self.assertEqual(json.loads(get("/api/matrix"))["rows"][0]["check"], "t")
            self.assertIn(b"NEO", get("/"))
            for bad in ("/results/../secret.json", "/results/%2e%2e/secret.json", "/results/nope.json"):
                with self.assertRaises(urllib.error.HTTPError):
                    get(bad)
            page = report.page({"clients": [], "versions": {}, "rows": [{"x": "</script>"}]})
            self.assertEqual(page.count("</script>"), 1)


if __name__ == "__main__":
    unittest.main()
