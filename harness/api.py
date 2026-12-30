"""The simulation API: the HTTP server that simulators talk to.

The routes and bodies follow hive's public API, so a simulator written for hive can
run here. neo adds optional fields only: `status` on a result, `rpc` and `engine`
on a started node. docs/simulators.md lists them.
"""
import datetime, json, os, re, secrets, threading, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import genesis, status
from .drivers import LaunchError


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class APIError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class Suite:
    def __init__(self, sid, req):
        self.id, self.tests, self.networks = sid, {}, set()
        self.name, self.description = req["name"], req.get("description", "")


class Test:
    def __init__(self, tid, req):
        self.id, self.nodes, self.shared, self.info = tid, {}, {}, {}
        self.name, self.description = req["name"], req.get("description", "")
        self.display, self.category = req.get("display_name", ""), req.get("category", "")
        self.start, self.end, self.result = now(), None, None


class Manager:
    """All state of one simulator run, and the result files it writes."""

    def __init__(self, clients, drivers, logdir, sim_name, sim_log, launch_timeout=180, on_result=None, metadata=None, loglevel=3):
        self.clients = {c.name: c for c in clients}
        self.drivers, self.logdir, self.sim_name, self.sim_log = drivers, logdir, sim_name, sim_log
        self.launch_timeout, self.on_result = launch_timeout, on_result
        self.metadata, self.loglevel = metadata or {}, loglevel
        self.lock, self.ids = threading.RLock(), 0
        self.sim_node = None                     # set when the simulator runs in docker
        self.suites, self.files, self.statuses, self.checks = {}, [], [], 0

    def next_id(self):
        with self.lock:
            self.ids += 1
            return self.ids

    def about(self):
        """What /hive answers. The EELS simulators need every field and an entry for each client."""
        return {"command": str(self.metadata.get("command", "neo.py")).split(), "commit": "neo", "date": now(),
                "clientFile": [{"client": c.name, "nametag": "", "dockerfile": c.dockerfile or "",
                                "build_args": {k: str(v) for k, v in {**c.build_args, **({"tag": c.tag} if c.tag else {})}.items()}}
                               for c in self.clients.values()]}

    # -- lookups
    def suite(self, sid):
        s = self.suites.get(int(sid))
        if not s:
            raise APIError(404, f"no running test suite {sid}")
        return s

    def test(self, sid, tid, running=True):
        t = self.suite(sid).tests.get(int(tid))
        if not t:
            raise APIError(404, f"no test case {tid} in suite {sid}")
        if running and t.result:
            raise APIError(409, f"test case {tid} has ended")
        return t

    def node(self, sid, tid, nid):
        t = self.test(sid, tid)
        n = t.nodes.get(nid) or t.shared.get(nid)
        if not n:
            raise APIError(404, f"no client {nid} in test case {tid}")
        return n

    # -- suites and tests
    def start_suite(self, req):
        if not req.get("name"):
            raise APIError(400, "suite name is empty")
        s = Suite(self.next_id(), req)
        with self.lock:
            self.suites[s.id] = s
        return s.id

    def start_test(self, sid, req):
        if not req.get("name"):
            raise APIError(400, "test name is empty")
        s, t = self.suite(sid), Test(self.next_id(), req)
        with self.lock:
            s.tests[t.id] = t
        return t.id

    def end_test(self, sid, tid, req):
        t = self.test(sid, tid)
        res = dict(req) if isinstance(req, dict) else {}
        if res.get("status") not in status.ALL:
            res["status"] = status.of(res)
        # `pass` is what hive tools read. Only a real PASS may look like one.
        res["pass"], res["details"] = res["status"] == status.PASS, str(res.get("details") or "")
        with self.lock:
            if t.result:
                raise APIError(409, f"test case {tid} has ended")
            t.result, t.end = res, now()
            self.statuses.append(res["status"])
            self.checks += t.category != "launch"
            nodes, t.nodes, t.shared = list(t.nodes.values()), {}, {}
        for n in nodes:
            n.stop()
        for i in t.info.values():                 # which part of a shared client's log belongs to this test
            i["logOffsets"]["end"] = self.log_size(i["logFile"])
        if self.on_result:
            self.on_result(self.suite(sid), t)

    def end_suite(self, sid):
        s = self.suite(sid)
        if any(not t.result for t in s.tests.values()):
            raise APIError(400, "suite still has running test cases")
        self.write(s)
        self.drop_networks(s)
        with self.lock:
            del self.suites[s.id]

    def drop_networks(self, s):
        """hive removes what a suite leaves behind. The simulator itself may still be connected."""
        for name in list(s.networks):
            for action in (("disconnect", "simulation"), ("remove", None)) if self.sim_node else (("remove", None),):
                try:
                    self.network(s.id, name, *action)
                except (APIError, LaunchError):
                    pass

    def write(self, s):
        took_part = {i["name"] for t in s.tests.values() for i in t.info.values()}
        for t in s.tests.values():                # also a client that never started, from "launch (name)"
            m = re.search(r"\(([^()]+)\)$", t.name)
            took_part |= set(m[1].split(", ")) & set(self.clients) if m else set()
        versions = {n: c.version for n, c in self.clients.items() if n in took_part}
        doc = {"id": s.id, "name": s.name, "description": s.description, "clientVersions": versions,
               "simulator": self.sim_name, "generator": "neo", "runMetadata": self.metadata, "testCases": {},
               "simLog": self.sim_log}
        for t in s.tests.values():
            doc["testCases"][str(t.id)] = {
                "name": t.name, "displayName": t.display, "category": t.category, "description": t.description,
                "start": t.start, "end": t.end, "summaryResult": t.result, "clientInfo": t.info}
        name = f"{int(datetime.datetime.now().timestamp())}-{secrets.token_hex(8)}.json"
        path = os.path.join(self.logdir, name)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1)
        os.replace(path + ".tmp", path)             # the viewer never sees half a file
        self.files.append(path)

    def shutdown(self, why):
        """Close what a crashed or timed-out simulator left open."""
        for s in list(self.suites.values()):
            for t in list(s.tests.values()):
                if not t.result:
                    try:
                        self.end_test(s.id, t.id, {"status": status.ERROR, "details": why})
                    except APIError:
                        pass
            self.write(s)
            self.drop_networks(s)
        self.suites.clear()

    def crashed(self, why):
        """The simulator ended with an error that none of its checks shows: write that down as one."""
        sid = self.start_suite({"name": self.sim_name, "description": "The simulator itself."})
        tid = self.start_test(sid, {"name": "simulator ends without an error"})
        self.checks -= 1                          # not a check of a client
        self.end_test(sid, tid, {"status": status.ERROR, "details": why})
        self.end_suite(sid)

    # -- clients
    def start_node(self, sid, tid, config, files):
        t = self.test(sid, tid)
        client = self.clients.get(config.get("client"))
        if not client:
            raise APIError(400, f"unknown client {config.get('client')!r}")
        # hive drops other names without a word, and its simulators rely on that
        env = {k: str(v) for k, v in (config.get("environment") or {}).items() if k.startswith("HIVE_")}
        env["HIVE_LOGLEVEL"] = env.get("HIVE_LOGLEVEL") or str(self.loglevel)
        if "/genesis.json" in files:
            try:
                if client.spec.get("hive"):
                    env = genesis.to_env(files["/genesis.json"], env)
                else:
                    files["/genesis.json"] = genesis.translate(files["/genesis.json"], env, client.spec.get("genesis_defaults"))
            except (ValueError, AttributeError, TypeError) as e:
                raise APIError(400, f"bad genesis.json: {e}")
        networks = config.get("networks") or []
        if isinstance(networks, str):
            networks = [x for x in networks.split(",") if x]
        rel = f"{client.name}/client-{secrets.token_hex(6)}.log"
        path = os.path.join(self.logdir, client.name, os.path.basename(rel))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        node = self.drivers[client.driver].start(client, env, files, [self.net(sid, x) for x in networks], path, self.launch_timeout)
        node.log = rel if client.driver != "endpoint" else ""
        with self.lock:
            late = t.result is not None
            if not late:
                t.nodes[node.id] = node
                t.info[node.id] = self.info(node)
        if late:                                  # the test ended while the client started
            node.stop()
            raise APIError(409, "test case ended during client start")
        out = {"id": node.id, "ip": node.ip}       # the Python client of hive fails on any other field
        return {**out, "rpc": node.rpc, "engine": node.engine} if config.get("neo") else out

    def info(self, node, begin=0):
        return {"id": node.id, "ip": node.ip, "name": node.client.name, "instantiatedAt": now(), "logFile": node.log,
                "logOffsets": {"begin": begin, "end": None}}

    def log_size(self, name):
        try:
            return os.path.getsize(os.path.join(self.logdir, name)) if name else 0
        except OSError:
            return 0

    def start_again(self, sid, tid, nid):
        node = self.node(sid, tid, nid)
        node.start_again(self.launch_timeout)
        return {"id": node.id, "ip": node.ip, "rpc": node.rpc, "engine": node.engine}

    def stop_node(self, sid, tid, nid):
        t, n = self.test(sid, tid), self.node(sid, tid, nid)
        n.stop()
        with self.lock:
            t.nodes.pop(nid, None)

    def register(self, sid, tid, nid, target):
        n, t = self.node(sid, tid, nid), self.test(sid, target)
        with self.lock:
            t.shared[nid], t.info[nid] = n, self.info(n, self.log_size(n.log))

    @staticmethod
    def net(sid, name):
        """Two suites may both have a network "network1"."""
        return name if name == "bridge" else f"{int(sid)}-{name}"

    def network(self, sid, name, action, node=None):
        s = self.suite(sid)
        d = self.drivers.get("docker")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise APIError(400, f"bad network name {name!r}")
        if action == "create":
            if name in s.networks:
                raise APIError(400, f"network {name} exists")
            if d:
                d.create_network(self.net(sid, name))
            s.networks.add(name)
            return
        if name != "bridge" and name not in s.networks:
            raise APIError(404, f"no network {name}")
        if action == "remove":
            if d:
                d.remove_network(self.net(sid, name))
            s.networks.discard(name)
            return
        if node == "simulation":                 # hive's name for the container of the simulator
            if not self.sim_node:
                raise APIError(501, "the simulator does not run in docker")
            return {"ip": d.network_ip, "connect": d.connect, "disconnect": d.disconnect}[action](self.net(sid, name), self.sim_node)
        n = next((t.nodes[node] for t in s.tests.values() if node in t.nodes), None)
        if not n:
            raise APIError(404, f"no client {node}")
        if n.client.driver == "docker":
            return {"ip": d.network_ip, "connect": d.connect, "disconnect": d.disconnect}[action](self.net(sid, name), n)
        if action == "disconnect":               # do not pretend to cut a link
            raise APIError(501, "network disconnect needs the docker driver")
        return n.ip if action == "ip" else None  # processes share the host network


def parse_form(ctype, body):
    """multipart/form-data, kept byte-exact because chain.rlp is binary."""
    m = re.search(r'boundary="?([^";]+)"?', ctype or "")
    if not m:
        raise APIError(400, "expected multipart/form-data")
    config, files = None, {}
    for part in (b"\r\n" + body).split(b"\r\n--" + m.group(1).encode())[1:]:
        if part.startswith(b"--"):
            break
        head, sep, data = part.partition(b"\r\n\r\n")
        name = re.search(rb'[; ]name="((?:[^"\\]|\\.)*)"', head)
        if not sep or not name:
            raise APIError(400, "bad form part")
        name = name.group(1).decode()
        if name == "config":
            config = json.loads(data)
        elif b"filename=" in head:
            files[name] = data
    if not isinstance(config, dict):
        raise APIError(400, "missing `config` form field")
    return any_case(config), files


N = r"([^/]+)"
T = rf"/testsuite/(\d+)/test/(\d+)"
ROUTES = [(m, re.compile(p + "$"), f) for m, p, f in [
    ("GET", "/hive", lambda m, b: m.about()),
    ("GET", "/clients", lambda m, b: [{"name": c.name, "version": c.version, "meta": c.meta()} for c in m.clients.values()]),
    ("POST", "/testsuite", lambda m, b: m.start_suite(b)),
    ("DELETE", r"/testsuite/(\d+)", lambda m, b, s: m.end_suite(s)),
    ("POST", r"/testsuite/(\d+)/test", lambda m, b, s: m.start_test(s, b)),
    ("POST", T, lambda m, b, s, t: m.end_test(s, t, b)),
    ("POST", T + "/node", lambda m, b, s, t: m.start_node(s, t, *b)),
    ("GET", T + "/node/" + N, lambda m, b, s, t, n: {"id": n, "name": m.node(s, t, n).client.name}),
    ("DELETE", T + "/node/" + N, lambda m, b, s, t, n: m.stop_node(s, t, n)),
    ("POST", T + f"/node/{N}/exec", lambda m, b, s, t, n: m.node(s, t, n).execute(command(b))),
    ("POST", T + f"/node/{N}/pause", lambda m, b, s, t, n: m.node(s, t, n).pause()),
    ("DELETE", T + f"/node/{N}/pause", lambda m, b, s, t, n: m.node(s, t, n).resume()),
    # not in hive: a crash that keeps the data, and the start after it
    ("POST", T + f"/node/{N}/kill", lambda m, b, s, t, n: m.node(s, t, n).kill()),
    ("POST", T + f"/node/{N}/start", lambda m, b, s, t, n: m.start_again(s, t, n)),
    ("POST", T + rf"/node/{N}/register/(\d+)", lambda m, b, s, t, n, x: m.register(s, t, n, x)),
    ("POST", rf"/testsuite/(\d+)/network/{N}", lambda m, b, s, w: m.network(s, w, "create")),
    ("DELETE", rf"/testsuite/(\d+)/network/{N}", lambda m, b, s, w: m.network(s, w, "remove")),
    ("GET", rf"/testsuite/(\d+)/network/{N}/{N}", lambda m, b, s, w, n: m.network(s, w, "ip", n)),
    ("POST", rf"/testsuite/(\d+)/network/{N}/{N}", lambda m, b, s, w, n: m.network(s, w, "connect", n)),
    ("DELETE", rf"/testsuite/(\d+)/network/{N}/{N}", lambda m, b, s, w, n: m.network(s, w, "disconnect", n)),
]]


def any_case(d):
    """hive is written in Go, which does not care about the case of a field name. Some simulators send "Name"."""
    return {**{k.lower(): v for k, v in d.items()}, **d} if isinstance(d, dict) else d


def command(body):
    cmd = body.get("command") if isinstance(body, dict) else None
    if not cmd or not all(isinstance(x, str) for x in cmd):
        raise APIError(400, "`command` must be a list of strings")
    return cmd


def serve(manager, host="127.0.0.1"):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_any(self):
            body = self.body()                       # always read it: the connection is reused
            try:
                for method, pattern, fn in ROUTES:
                    m = pattern.match(self.path)
                    if m and method == self.command:
                        ctype = self.headers.get("content-type") or ""
                        if self.path.endswith("/node") and method == "POST":
                            body = parse_form(ctype, body)
                        elif method == "POST":
                            body = any_case(json.loads(body)) if body.strip() else {}
                        return self.reply(200, fn(manager, body, *m.groups()))
                raise APIError(404, f"no such endpoint: {self.command} {self.path}")
            except APIError as e:
                self.reply(e.code, {"error": str(e)})
            except ValueError as e:
                self.reply(400, {"error": f"bad request: {e}"})
            except LaunchError as e:
                self.reply(500, {"error": str(e)})
            except Exception as e:                   # a harness bug must reach the test result
                traceback.print_exc()
                self.reply(500, {"error": f"{type(e).__name__}: {e}"})

        do_GET = do_POST = do_DELETE = handle_any

        def body(self):
            if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
                out = b""                            # Go's multipart upload is chunked
                while True:
                    size = int(self.rfile.readline().split(b";")[0], 16)
                    if not size:
                        while self.rfile.readline().strip():
                            pass
                        return out
                    out += self.rfile.read(size)
                    self.rfile.readline()
            return self.rfile.read(int(self.headers.get("content-length") or 0))

        def reply(self, code, obj):
            data = json.dumps(obj).encode()          # "null" and not an empty body: hive's clients read it as JSON
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer((host, 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
