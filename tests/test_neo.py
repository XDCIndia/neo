"""Self-tests. They use a mock node, so they need no client and no network."""
import json, os, sys, tempfile, threading, unittest, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import simlib
from harness import api, cli, drivers, genesis, inventory, report, status, view
from simlib import chains, eth, evmgen

sys.path.insert(0, os.path.join(ROOT, "tests"))
import minievm


class MockNode:
    """A tiny JSON-RPC server. `replies` maps a method to a result, an exception or a function."""

    def __init__(self, **replies):
        node = self
        self.replies = {"eth_chainId": "0x1", "web3_clientVersion": "Mock/v1", **replies}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["content-length"])))
                data = json.dumps([self.one(x) for x in q] if isinstance(q, list) else self.one(q)).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def one(self, q):
                r = node.replies.get(q["method"], {"code": -32601, "message": "method not found"})
                r = r(*q["params"]) if callable(r) else r
                return {"jsonrpc": "2.0", "id": q["id"], "error" if isinstance(r, dict) and "code" in r else "result": r}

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


    def test_points(self):
        """The table and the general path agree, also at the edges."""
        for k in (1, 2, 15, 16, 17, 2**128, eth.N - 1, eth.test_key("p")):
            slow, p, n = None, eth.G, k
            while n:
                slow, p, n = eth._add(slow, p) if n & 1 else slow, eth._add(p, p), n >> 1
            self.assertEqual(eth._mul(k), slow)
            self.assertEqual(eth._mul(k, eth._mul(3)), eth._mul(3 * k % eth.N))
        self.assertIsNone(eth._mul(0))

    def test_typed_transactions(self):
        key, to = eth.test_key("t"), "0x" + "35" * 20
        auth = eth.authorization(key, 1, to, 0)
        for kind, more in ((1, {}), (2, {"tip": 1}), (4, {"tip": 1, "auths": [auth]})):
            raw, h = eth.typed_tx(key, 1, 9, to, 5, access=[(to, [1])], **more)
            raw = bytes.fromhex(raw[2:])
            body = eth.unrlp(raw[1:])
            self.assertEqual((raw[0], h), (kind, "0x" + eth.keccak(raw).hex()))
            sig = b"".join(x.rjust(32, b"\0") for x in body[-2:]) + (body[-3] or b"\0")
            self.assertEqual(eth.recover(eth.keccak(raw[:1] + eth.rlp(body[:-3])), sig), eth.address(key))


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

    def test_addresses_get_a_prefix(self):
        """Nethermind reads no other form. An XDPoS genesis stays as it is."""
        raw = lambda cfg: json.dumps({"config": cfg, "alloc": {"ab" * 20: {"balance": "0x1"}, "0x" + "cd" * 20: {"balance": "0x2"}}}).encode()
        keys = lambda cfg: list(json.loads(genesis.translate(raw(cfg), {}))["alloc"])
        self.assertEqual(keys({}), ["0x" + "ab" * 20, "0x" + "cd" * 20])
        self.assertEqual(keys({"XDPoS": {}}), ["ab" * 20, "0x" + "cd" * 20])

    def test_reorg_heads_are_not_final(self):
        """A client may refuse to leave a finalized block, so only a test that says so finalizes one."""
        from simlib.engine import Client, ZERO
        sent = []
        node = mock.Mock(engine=lambda method, *params, secret: sent.append(params[0]))
        node.name = "x"
        Client(node).head("0x01")
        Client(node).head("0x02", safe="0x01", final="0x01")
        self.assertEqual([(s["safeBlockHash"], s["finalizedBlockHash"]) for s in sent], [(ZERO, ZERO), ("0x01", "0x01")])

    def test_genesis_and_hive_variables_agree(self):
        g = chains.ethereum_genesis(last="osaka")
        env = genesis.to_env(json.dumps(g).encode(), {"HIVE_CHAIN_ID": "9"})
        self.assertEqual((env["HIVE_CHAIN_ID"], env["HIVE_FORK_LONDON"], env["HIVE_OSAKA_TIMESTAMP"]), ("9", "0", "0"))
        back = json.loads(genesis.translate(json.dumps({**g, "config": {}}).encode(), env))["config"]
        self.assertEqual(back["blobSchedule"], g["config"]["blobSchedule"])
        self.assertEqual({k: v for k, v in back.items() if k.endswith(("Block", "Time")) and k in g["config"]},
                         {k: v for k, v in g["config"].items() if k.endswith(("Block", "Time"))})
        self.assertEqual(back["depositContractAddress"], genesis.DEPOSITS)
        with self.assertRaises(ValueError):
            genesis.to_env(json.dumps(chains.xdpos_genesis([1])).encode(), {})

    def test_hive_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            for path, text in (("simulators/a/b/Dockerfile", ""), ("clients/reth/Dockerfile", ""), ("clients/reth/hive.yaml", 'roles:\n  - "eth1"\n  - eth1_snap\n'),
                               ("clients/teku/Dockerfile", ""), ("clients/teku/hive.yaml", "roles:\n - beacon\n"), ("clients/go-ethereum/Dockerfile", "")):
                os.makedirs(os.path.dirname(os.path.join(d, path)), exist_ok=True)
                with open(os.path.join(d, path), "w") as f:
                    f.write(text)
            self.addCleanup(inventory.use_hive, "")
            inventory.use_hive(d)
            self.assertEqual([s.name for s in inventory.simulators("^hive/")], ["hive/a/b"])
            self.assertEqual(inventory.hive_client_names(), ["teku"])            # neo has its own geth and reth
            self.assertFalse(inventory.load_client("go-ethereum").spec.get("hive"))
            self.assertEqual(inventory.load_client("teku").roles, ["beacon"])    # the engine role is for execution clients
            reth = inventory.load_client("reth")
            with mock.patch.dict(os.environ, {"NEO_RETH_BIN": sys.executable}):
                self.assertEqual((drivers.choose(reth, "", {}), reth.spec.get("hive")), ("process", None))
            self.assertEqual((drivers.choose(reth, "docker", {}), reth.spec.get("hive")), ("docker", True))     # ours has no Dockerfile
            self.assertEqual(reth.roles, ["eth1", "eth1_snap", "engine"])
            inventory.use_hive(d, first=True)
            self.assertTrue(inventory.load_client("go-ethereum").spec.get("hive"))
            inventory.use_hive(d)
            with self.assertRaises(inventory.ConfigError):
                inventory.use_hive(os.path.join(d, "clients"))

    def test_recorded_v1_chain(self):
        """The recording belongs to the genesis of today, and its blocks are linked."""
        data, blocks = chains.v1_blocks(), []
        while data:
            head = data[0] - 0xf7
            size = 1 + head + int.from_bytes(data[1:1 + head], "big")
            blocks.append(eth.unrlp(data[:size])[0])
            data = data[size:]
        self.assertGreater(len(blocks), chains.V1_SWITCH - 50)
        self.assertLess(len(blocks), chains.V1_SWITCH)
        for a, b in zip(blocks, blocks[1:]):
            self.assertEqual(b[0], eth.keccak(eth.rlp(a)))
        self.assertGreater(int.from_bytes(blocks[0][11], "big"), chains.V1_START)

    def test_long_suites_are_summed_up(self):
        rows = [{"suite": s, "check": str(i), "category": "", "cells": {"c": {"status": "PASS"}}} for s, n in (("big", report.LONG + 1), ("small", 2)) for i in range(n)]
        text = report.markdown({"clients": ["c"], "versions": {}, "rows": rows})
        self.assertIn(f"| big | {report.LONG + 1} PASS |", text)
        self.assertEqual((text.count("| big |"), text.count("| small |")), (1, 3))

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
            return mock.Mock(stdout=b"true" if "{{.State.Running}}" in a else out.get(a[0], b""), returncode=0)
        c = inventory.load_client("go-ethereum")
        c.image = "img"
        with mock.patch.object(drivers, "docker", fake), mock.patch.object(drivers.subprocess, "Popen"), tempfile.TemporaryDirectory() as d:
            n = drivers.DockerDriver("r").start(c, {"HIVE_CHECK_LIVE_PORT": "0"}, {"/genesis.json": b"{}"}, [], os.path.join(d, "l"), 5)
        self.assertEqual((n.ip, n.rpc), ("172.17.0.2", "http://127.0.0.1:4000"))
        self.assertEqual([a[0] for a in calls][:3], ["create", "cp", "start"])


class Fuzz(unittest.TestCase):
    """The fuzzer against a small EVM. Each planted bug must be found, and equal clients must not differ."""

    def fuzz(self, bugs, cases, only=".", **more):
        nodes = [MockNode(eth_call=minievm.eth_call(b)) for b in bugs]
        for n in nodes:
            self.addCleanup(n.close)
        with tempfile.TemporaryDirectory() as d, open(os.devnull, "w") as null, mock.patch("sys.stdout", null), mock.patch("sys.stderr", null):
            code = cli.main(["--sim", "fuzz/evm", "--client", ",".join(f"c{i}={n.url}" for i, n in enumerate(nodes)), "--set", "live=yes",
                             "--set", f"cases={cases}", *(x for k, v in more.items() for x in ("--set", f"{k}={v}")), "--sim.limit", "/" + only, "--results-root", d])
            docs = [doc for _, doc in report.load(d)]
        self.docs = {t["name"]: t["summaryResult"] for doc in docs for t in doc["testCases"].values()}
        return code

    def test_same_seed_same_program(self):
        a, b, c = (evmgen.harness(evmgen.Gen(s, 5, evmgen.FORK_OPS).genes()) for s in (1, 1, 2))
        self.assertTrue(a == b != c)

    def test_equal_clients_agree(self):
        self.assertEqual(self.fuzz(["", ""], 25), 0, self.docs)

    def test_batches_find_what_single_calls_find(self):
        for batch in (1, 7):
            self.assertEqual(self.fuzz(["", "storage"], 40, "^programs$", batch=batch), 1, batch)
            self.assertIn("different findings in 40 programs", self.docs["programs (c0, c1)"]["details"], self.docs)

    def test_oracle_blames_the_wrong_client(self):
        self.assertEqual(self.fuzz(["", "byte", "modexp"], 60, "arithmetic|precompiles"), 1)
        got = {n: r["status"] for n, r in self.docs.items() if not n.startswith("client launch")}
        self.assertEqual(got, {"arithmetic (c0)": "PASS", "arithmetic (c1)": "FAIL", "arithmetic (c2)": "PASS",
                               "precompiles (c0)": "PASS", "precompiles (c1)": "PASS", "precompiles (c2)": "FAIL"}, self.docs)

    def test_difference_is_found_and_shrunk(self):
        self.assertEqual(self.fuzz(["", "storage"], 120, "programs"), 1)
        found = [r for n, r in self.docs.items() if n.startswith("programs differ")]
        self.assertTrue(found, self.docs)
        small = found[0]["details"].split("Smallest program")[1].split("seed ")[0]
        self.assertIn("SSTORE", small)
        self.assertLessEqual(len(small.strip().splitlines()) - 1, 4, small)

    def test_shrinker_keeps_the_same_failure(self):
        genes = [{"kind": "x", "ops": [["PUSH", 2**200 + n]], "out": 1} for n in range(30)]
        has = lambda g, n: any(o[1] % 2**64 == n for x in g for o in x["ops"])
        small = evmgen.shrink(genes, lambda g: has(g, 7) and has(g, 21))
        self.assertEqual(sorted(x["ops"][0][1] for x in small), [7, 21])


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

    def test_official_python_client_of_hive(self):
        """It sends "Name", and fails on a reply with a field that it does not know."""
        from harness import api
        self.assertEqual(api.any_case({"Name": "x", "a": 1})["name"], "x")
        self.assertEqual(api.any_case([1]), [1])
        m = api.Manager([], {}, tempfile.gettempdir(), "s", "s.log")
        with self.assertRaises(api.APIError):
            m.start_suite({"name": ""})
        self.assertEqual(m.start_suite(api.any_case({"Name": "eels", "Description": "d"})), 1)
        c = mock.Mock(build_args={"n": 1}, tag="t1", dockerfile="")
        c.name = "geth_t1"
        info = api.Manager([c], {}, tempfile.gettempdir(), "s", "s.log", metadata={"command": "neo.py --sim x"}).about()
        self.assertEqual((info["command"], info["clientFile"]), (["neo.py", "--sim", "x"], [
            {"client": "geth_t1", "nametag": "", "dockerfile": "", "build_args": {"n": "1", "tag": "t1"}}]))
        # hive calls the container of the simulator "simulation"
        docker = mock.Mock()
        m = api.Manager([], {"docker": docker}, tempfile.gettempdir(), "s", "s.log")
        sid = m.start_suite({"name": "x"})
        m.network(sid, "n1", "create")
        with self.assertRaises(api.APIError):
            m.network(sid, "n1", "connect", "simulation")
        m.sim_node = object()
        m.network(sid, "n1", "connect", "simulation")
        docker.connect.assert_called_once_with(f"{sid}-n1", m.sim_node)
        other = m.start_suite({"name": "y"})
        m.network(other, "n1", "create")             # the same name in another suite is another network
        m.end_suite(sid)
        docker.remove_network.assert_called_once_with(f"{sid}-n1")

    def test_a_client_that_did_not_start_is_a_failure(self):
        from harness import report
        case = {"name": "empty genesis (geth)", "summaryResult": {"pass": False, "status": "FAIL"}, "clientInfo": {}}
        doc = lambda **k: {"name": "genesis", "testCases": {"1": {**case, **k}}, "clientVersions": {"geth": "v"}}
        self.assertEqual(report.matrix([("f", doc())])["rows"][0]["cells"]["geth"]["status"], "FAIL")
        self.assertEqual(report.matrix([("f", doc(name="two nodes"))])["rows"][0]["cells"]["no client"]["status"], "FAIL")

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

    def test_a_simulator_that_ends_with_an_error_is_seen(self):
        """All checks passed, but the simulator did not end well: that must not look like success."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "main.py"), "w") as f:
                f.write("import sys\nfrom simlib import Simulation\ns = Simulation()\nwith s.suite('x') as x:\n"
                        "    x.end_test(x.start_test('good'), 'PASS', '')\nprint('teardown broke')\nsys.exit(1)\n")
            sim = inventory.Simulator("broken", d)
            sim.spec = {"run": ["python3", "main.py"]}
            with mock.patch.object(inventory, "simulators", lambda *a: [sim]):
                code, docs = run_neo("--sim", "broken", "--client", "m=" + self.node().url)
        self.assertEqual(code, 1)
        got = {t["name"]: t["summaryResult"] for doc in docs for t in doc["testCases"].values()}
        self.assertEqual({k: v["status"] for k, v in got.items()}, {"good": "PASS", "simulator ends without an error": "ERROR"})
        self.assertIn("teardown broke", got["simulator ends without an error"]["details"])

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
