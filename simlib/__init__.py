"""Library for writing neo simulators in Python. See docs/simulators.md.

    sim = Simulation()
    with sim.suite("smoke", "Basic checks.") as s:
        for c in sim.clients("live"):
            with s.client(c) as node:
                s.check(node, "chain id", lambda: node.rpc("eth_chainId"))

A check passes when it returns. It raises Fail, Unsupported, Unclear, NotTested or
NotApplicable for any other grade. What it returns becomes the test details.
"""
import base64, concurrent.futures, contextlib, hashlib, hmac, http.client, json, os, re, shlex, sys, threading, time
import traceback, urllib.error, urllib.request, uuid


class Skipped(Exception):
    """The client did not start. Its launch test already holds the reason."""


class Outcome(Exception):
    status = "ERROR"


class Fail(Outcome): status = "FAIL"
class Unsupported(Outcome): status = "UNSUPPORTED"
class Unclear(Outcome): status = "UNCLEAR"
class NotTested(Outcome): status = "NOT TESTED"
class NotApplicable(Outcome): status = "N/A"


class TransportError(Exception):
    """No usable JSON-RPC answer. It says nothing about the client's features."""


class RPCError(Exception):
    def __init__(self, method, err):
        err = err if isinstance(err, dict) else {"message": str(err)}
        self.method, self.code, self.data = method, err.get("code"), err.get("data")
        self.message = str(err.get("message"))
        more = f" {json.dumps(self.data)[:300]}" if self.data not in (None, "0x") else ""
        super().__init__(f"{method}: error {self.code}: {self.message}{more}")

    @property
    def no_method(self):
        return self.code == -32601 or bool(re.search(
            r"\bmethod\b.*(not (exist|found|available|supported|allowed|whitelisted))|(unknown|unsupported) method",
            self.message, re.I))


def post(url, body, headers=None, timeout=20, tries=4):
    """POST JSON. Retries only what a busy public endpoint causes."""
    wait = 0.5
    for left in range(tries - 1, -1, -1):
        req = urllib.request.Request(url, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "User-Agent": "neo-harness/1.0", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read()[:2000]
            try:
                doc = json.loads(text)               # some servers send errors with a 4xx status
                if isinstance(doc, dict) and "error" in doc and e.code not in (429, 502, 503, 504):
                    return doc
            except ValueError:
                pass
            if e.code not in (429, 500, 502, 503, 504) or not left:
                raise TransportError(f"HTTP {e.code} from {public_url(url)}: {text[:200].decode('utf-8', 'replace')}")
        except (OSError, http.client.HTTPException) as e:
            if not left:
                raise TransportError(f"{public_url(url)}: {e}")
        except ValueError as e:
            raise TransportError(f"{public_url(url)} did not answer with JSON: {e}")
        time.sleep(wait)
        wait *= 2


def rpc_call(url, method, params, headers=None, timeout=20, tries=4):
    res = post(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers, timeout, tries)
    if not isinstance(res, dict):
        raise TransportError(f"{public_url(url)}: answer is not a JSON-RPC object")
    if res.get("error") is not None:
        raise RPCError(method, res["error"])
    if "result" not in res:
        raise Fail(f"{method}: the answer has neither `result` nor `error`: {json.dumps(res)[:200]}")
    return res["result"]


def public_url(url):
    """The URL without what may be an API key: user, path and query."""
    m = re.match(r"(https?://)(?:[^/@]*@)?([^/?#]+)(.*)", url)
    return f"{m[1]}{m[2]}" + ("/<hidden>" if m[3].strip("/") else "") if m else url


def quote_re(text):
    """re.escape, but it leaves the characters alone that need no escape."""
    return re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", text)


CALLS = threading.local()        # what the check that runs in this thread has called


class ClientType:
    def __init__(self, d):
        self.name, self.version, meta = d["name"], d.get("version", ""), d.get("meta") or {}
        self.base = self.name.partition("_")[0]      # the name without a version tag
        self.roles, self.reference = meta.get("roles") or ["eth1"], meta.get("reference", "")
        self.arg = meta.get("arg") or self.name      # how to name it on the command line
        self.statetest = meta.get("statetest") or []  # a command that runs a state test file, without a node

    def has(self, *roles):
        return all(r in self.roles for r in roles)


class Node:
    """A client that is running for this suite."""

    def __init__(self, suite, test, ctype, d):
        self.suite, self.test, self.type, self.name = suite, test, ctype, ctype.name
        self.path = f"{test}/node/{d['id']}"
        self.found(d)

    def found(self, d):
        self.id, self.ip = d["id"], d.get("ip", "")
        in_container = os.path.exists("/.dockerenv") and self.ip
        self.url = f"http://{self.ip}:8545" if in_container or not d.get("rpc") else d["rpc"]
        self.engine_url = f"http://{self.ip}:8551" if in_container or not d.get("engine") else d["engine"]

    def rpc(self, method, *params, **kw):
        start = time.time()
        try:
            return rpc_call(self.url, method, list(params), **kw)
        finally:
            if hasattr(CALLS, "slow"):
                CALLS.slow.append((time.time() - start, f"{self.name} {method}"))

    def head(self):
        return num(self.rpc("eth_blockNumber"))

    def block(self, n="latest", full=False):
        b = self.rpc("eth_getBlockByNumber", hex(n) if isinstance(n, int) else n, full)
        if b is None:
            raise Unclear(f"block {n} is not known to {self.name}")
        return b

    def engine(self, method, *params, secret):
        enc = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=")
        msg = enc(b'{"alg":"HS256","typ":"JWT"}') + b"." + enc(json.dumps({"iat": int(time.time())}).encode())
        token = msg + b"." + enc(hmac.new(secret, msg, hashlib.sha256).digest())
        return rpc_call(self.engine_url, method, list(params), {"Authorization": "Bearer " + token.decode()})

    def _api(self, method, path="", body=None):
        return self.suite.sim.api(method, self.path + path, body)

    def execute(self, *argv): return self._api("POST", "/exec", {"command": list(argv)})
    paused, needs = False, ()

    def pause(self):
        self._api("POST", "/pause")
        self.paused = True

    def resume(self):
        self._api("DELETE", "/pause")
        self.paused = False

    def crash(self):
        """SIGKILL. The data directory stays for start_again()."""
        self._api("POST", "/kill")

    def start_again(self): self.found(self._api("POST", "/start"))
    def stop(self): self._api("DELETE")

    def enode(self):
        r = self.execute("enode.sh")
        if r["exitCode"] or not r["stdout"].startswith("enode://"):
            raise Unclear(f"{self.name}: enode.sh gave no enode: {(r['stdout'] + r['stderr'])[:300]}")
        return r["stdout"].strip()

    def curl(self, method, *params):
        """The same call for a person to repeat."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
        return f"curl -s -H 'content-type: application/json' -d {shlex.quote(body)} {shlex.quote(public_url(self.url))}"


class Suite:
    def __init__(self, sim, name):
        self.sim, self.name = sim, name

    def start_test(self, name, description="", display="", category=""):
        tid = self.sim.api("POST", self.path + "/test", {"name": name, "description": description,
                                                         "display_name": display, "category": category})
        return f"{self.path}/test/{tid}"

    def end_test(self, test, status, details):
        self.sim.api("POST", test, {"pass": status == "PASS", "status": status, "details": details})

    @contextlib.contextmanager
    def client(self, ctype, files=None, env=None, name="client launch", networks=()):
        """Start a client. Its launch is a test case of its own, open while it runs."""
        with self.group(name, ctype.name) as g:
            yield g.start(ctype, files, env, networks)

    @contextlib.contextmanager
    def group(self, name, client="", description=""):
        """One test case that owns several clients, for a whole network."""
        test = self.start_test(f"{name} ({client})" if client else name, description, name, "launch")
        status, details = "PASS", ""
        try:
            yield Group(self, test)
        except Exception as e:
            status, details = grade(e)
            traceback.print_exc()
            raise Skipped(details) from e
        finally:
            self.end_test(test, status, details)

    def check(self, nodes, name, fn, category="", description="", repro="", also=()):
        """Run one check. Returns its grade, or None when --sim.limit leaves it out.
        `also` names clients that the check needs besides `nodes`, for the repeat command."""
        if not self.sim.wanted(self.name, name):
            return None
        nodes = nodes if isinstance(nodes, (list, tuple)) else [nodes]
        who = ", ".join(dict.fromkeys(n.name for n in nodes))
        test = self.start_test(f"{name} ({who})", description, name, category)
        for n in nodes:
            self.sim.api("POST", f"{n.path}/register/{test.rsplit('/', 1)[1]}")
        outer, CALLS.slow = getattr(CALLS, "slow", None), []          # a check may run others
        try:
            out = fn()
            status, details = "PASS", "" if out is None else out if isinstance(out, str) else json.dumps(out)
        except Exception as e:
            status, details = grade(e)
        # A pattern matches anywhere, so ^ and $ make the repeat command run this test only.
        limit = f"^{quote_re(self.name)}$/^{quote_re(name)}$"
        args = ",".join(dict.fromkeys([n.type.arg for n in nodes] + [a for n in nodes for a in n.needs] + list(also)))
        details += f"\n\nrepeat: python3 neo.py --sim {os.environ.get('NEO_SIM_NAME', '')} " \
                   f"--client {shlex.quote(args)} --sim.limit {shlex.quote(limit)}"
        details += f"\n{repro}" if repro else ""
        slow = [x for x in sorted(CALLS.slow, reverse=True)[:5] if x[0] > 0.5]
        del CALLS.slow
        if outer is not None:
            CALLS.slow = outer
        details += "\nslow calls: " + ", ".join(f"{name} {t:.1f}s" for t, name in slow) if slow else ""
        self.end_test(test, status, details)
        return status


class Group:
    def __init__(self, suite, test):
        self.suite, self.test = suite, test

    def start(self, ctype, files=None, env=None, networks=()):
        config = {"neo": True, "client": ctype.name, "environment": env or {}, "networks": list(networks)}
        d = self.suite.sim.upload(self.test + "/node", config, files or {})
        return Node(self.suite, self.test, ctype, d)

    def start_all(self, calls):
        """Several clients at the same time. `calls`: the arguments of start(), for each one."""
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            return list(pool.map(lambda a: self.start(*a), calls))


def grade(e):
    """The grade for whatever a check raised."""
    if isinstance(e, Outcome):
        return e.status, str(e)
    if isinstance(e, RPCError):
        return ("UNSUPPORTED" if e.no_method else "UNCLEAR"), str(e)
    if isinstance(e, TransportError):
        return "ERROR", str(e)
    where = traceback.extract_tb(e.__traceback__)[-1]
    if isinstance(e, (KeyError, TypeError, ValueError, AttributeError, IndexError)):
        # Almost always a reply of an unexpected shape, but it may be a bug in the check.
        return "ERROR", f"unexpected reply, {type(e).__name__}: {e} ({os.path.basename(where.filename)}:{where.lineno})"
    return "ERROR", f"{type(e).__name__}: {e}"


class Simulation:
    def __init__(self, url=None):
        self.url = url or os.environ.get("HIVE_SIMULATOR")
        if not self.url:
            sys.exit("HIVE_SIMULATOR is not set. Start simulators with: python3 neo.py --sim ...")
        suite, _, test = os.environ.get("HIVE_TEST_PATTERN", "").partition("/")
        self.suite_re, self.test_re = re.compile(suite), re.compile(test)
        self.parallelism = int(os.environ.get("HIVE_PARALLELISM") or 1)
        self.reference = os.environ.get("NEO_REFERENCE", "")
        self.settings = json.loads(os.environ.get("NEO_SETTINGS") or "{}")
        self.seed = int(os.environ.get("HIVE_RANDOM_SEED") or 1)

    def api(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data, headers or {"content-type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                text = r.read()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read())["error"]
            except (ValueError, KeyError):
                msg = f"HTTP {e.code}"
            raise TransportError(msg)

    def setting(self, name, default):
        """The value of --set name=..., in the type of the default."""
        v = self.settings.get(name)
        return default if v is None else type(default)(v)

    def save(self, name, data):
        """Keep a finding next to the results, so that it can be run again. Returns its path."""
        folder = os.environ.get("NEO_FINDINGS") or "findings"
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        return path

    def upload(self, path, config, files):
        b = uuid.uuid4().hex
        parts = [f'--{b}\r\ncontent-disposition: form-data; name="config"\r\n\r\n{json.dumps(config)}\r\n'.encode()]
        for name, data in files.items():
            data = json.dumps(data).encode() if isinstance(data, dict) else data.encode() if isinstance(data, str) else data
            head = f'--{b}\r\ncontent-disposition: form-data; name="{name}"; filename="{os.path.basename(name)}"\r\n\r\n'
            parts.append(head.encode() + data + b"\r\n")
        raw = b"".join(parts) + f"--{b}--\r\n".encode()
        return self.api("POST", path, raw=raw, headers={"content-type": f"multipart/form-data; boundary={b}"})

    def clients(self, *roles):
        return [c for c in map(ClientType, self.api("GET", "/clients")) if c.has(*roles)]

    def wanted(self, suite, test=None):
        return bool(self.suite_re.search(suite) and (test is None or self.test_re.search(test)))

    @contextlib.contextmanager
    def suite(self, name, description=""):
        s = Suite(self, name)
        s.path = f"/testsuite/{self.api('POST', '/testsuite', {'name': name, 'description': description})}"
        try:
            yield s
        finally:
            self.api("DELETE", s.path)

    def each(self, items, fn):
        """Run fn for each item, several at a time. One that fails does not stop the others."""
        def one(x):
            with contextlib.suppress(Skipped):
                fn(x)
        with concurrent.futures.ThreadPoolExecutor(self.parallelism) as pool:
            for f in [pool.submit(one, x) for x in items]:
                f.result()


# ---------------------------------------------------------------- helpers for checks

def num(x):
    """A quantity as JSON-RPC sends it: 0x-hex. Plain numbers are accepted."""
    if isinstance(x, bool) or x is None:
        raise ValueError(f"not a number: {x!r}")
    return x if isinstance(x, int) else int(x, 16)


def wait_until(fn, timeout, step=1.0):
    """The first true value of fn, or None. RPC trouble while waiting counts as not yet."""
    end = time.time() + timeout
    while True:
        try:
            v = fn()
            if v:
                return v
        except (RPCError, TransportError):
            pass
        if time.time() >= end:
            return None
        time.sleep(step)


def expect(ok, why):
    if not ok:
        raise Fail(why)
