"""Finds clients and simulators, and turns command-line names into definitions."""
import json, os, re, shutil

from simlib import public_url

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIVE = ""           # a checkout of ethereum/hive, from --hive
HIVE_FIRST = False  # --hive.clients: hive's definition of a client wins over ours


class ConfigError(Exception):
    pass


class Client:
    """One client to test: a definition from clients/<name>/ plus overrides."""

    def __init__(self, name, spec, directory=None, tag="", nametag=""):
        self.base, self.dir, self.tag = name, directory, tag
        self.name = f"{name}_{nametag or tag}" if (nametag or tag) else name
        self.spec = spec
        self.roles = spec.get("roles", ["eth1"])
        self.rpc = spec.get("rpc", "")
        self.env = dict(spec.get("env", {}))
        self.build_args = dict(spec.get("build_args", {}))
        self.dockerfile = spec.get("dockerfile", "")
        self.binary = ""
        self.driver = ""
        self.version = ""
        self.image = ""

    def find_binary(self, given=""):
        """--client.bin first, then the client's own variable, then PATH."""
        for cand in (given, os.environ.get(self.spec.get("binary_env") or "", "")):
            if cand:
                path = os.path.abspath(os.path.expanduser(cand))
                if not os.access(path, os.X_OK):
                    raise ConfigError(f"{self.name}: {path} is not an executable file")
                return path
        return shutil.which(self.spec["binary"]) or "" if self.spec.get("binary") else ""

    def arg(self):
        """What to type after --client to get this client again."""
        if self.dir:
            return self.name
        return f"{self.name}:{'+'.join(self.roles)}={public_url(self.rpc)}"

    def meta(self):
        roles = list(self.roles)
        # "launch" and "live" tell a simulator what it can do with this client.
        roles.append("live" if self.driver == "endpoint" else "launch")
        script = os.path.join(self.dir or "", "bin", "statetest.sh")
        # A command that runs a state test without a node. Only a local binary has one.
        local = self.driver == "process" and "statetest" in roles and self.binary
        return {"roles": roles, "driver": self.driver,
                "statetest": ["env", f"NEO_BIN={self.binary}", "bash", script] if local else [],
                "reference": self.spec.get("reference", ""), "arg": self.arg()}


def client_names():
    base = os.path.join(ROOT, "clients")
    return sorted(d for d in os.listdir(base) if os.path.isfile(os.path.join(base, d, "client.json")))


def use_hive(path, first=False):
    """Add the simulators and the clients of a hive checkout to those of neo."""
    global HIVE, HIVE_FIRST
    if first and not path:
        raise ConfigError("--hive.clients needs --hive DIR")
    if path and not os.path.isdir(os.path.join(path, "simulators")):
        raise ConfigError(f"--hive {path}: no `simulators` folder. Give a checkout of https://github.com/ethereum/hive")
    HIVE, HIVE_FIRST = os.path.abspath(path) if path else "", first


def hive_client(name):
    """(folder, spec) of a client that hive defines, or None."""
    d = os.path.join(HIVE, "clients", name)
    if not HIVE or not os.path.isfile(os.path.join(d, "Dockerfile")):
        return None
    try:
        with open(os.path.join(d, "hive.yaml"), encoding="utf-8") as f:
            roles = re.findall(r"^\s*-\s*[\"']?([\w-]+)", f.read(), re.M)
    except OSError:
        roles = ["eth1"]
    return d, {"description": "defined by hive", "roles": roles + ["engine"] * ("eth1" in roles), "hive": True}


def hive_client_names():
    base = os.path.join(HIVE, "clients")
    return [n for n in sorted(os.listdir(base)) if n not in client_names() and hive_client(n)] if HIVE else []


def load_client(name, tag="", nametag="", override=None):
    directory = os.path.join(ROOT, "clients", name)
    path = os.path.join(directory, "client.json")
    ok = re.fullmatch(r"[A-Za-z0-9.-]+", name)
    if ok and os.path.isfile(path) and not (HIVE_FIRST and hive_client(name)):
        spec = read_json(path)
    elif ok and hive_client(name):
        directory, spec = hive_client(name)
    else:
        raise ConfigError(f"unknown client {name!r}. Known: {', '.join(client_names() + hive_client_names())}. "
                          f"For a running node use name=http://host:port")
    for k, v in (override or {}).items():
        spec[k] = {**spec.get(k, {}), **v} if isinstance(v, dict) else v
    return Client(name, spec, directory, tag, nametag)


def endpoint(name, url, extra=None):
    if not re.match(r"https?://", url):
        raise ConfigError(f"{name}: {url!r} is not an http(s) URL")
    return Client(name, {"roles": ["eth1"], **(extra or {}), "rpc": url})


def parse_clients(text):
    """`xone,go-ethereum_v1.16.0,mynode=http://127.0.0.1:8545`"""
    out = []
    for item in filter(None, (x.strip() for x in text.split(","))):
        if "=" in item:
            name, url = item.split("=", 1)
            # name:role+role=url gives an ad-hoc endpoint more roles than eth1
            name, _, roles = name.partition(":")
            if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                raise ConfigError(f"bad client name {name!r}")
            out.append(endpoint(name, url, {"roles": roles.split("+")} if roles else None))
        else:
            name, _, tag = item.partition("_")
            out.append(load_client(name, tag))
    return out


def parse_config(path):
    """A run file. Accepts hive-style entries (as JSON) and xcheck 0.1's clients.json."""
    cfg = read_json(path)
    clients, sims, ref = [], {}, ""
    if isinstance(cfg, dict):                       # xcheck 0.1
        ref = cfg.get("reference", "")
        entries = [{"client": n, **c} for n, c in cfg.get("clients", {}).items()]
        unused = sorted({k for e in entries for k in ("start", "stop", "fixture_cmd") if e.pop(k, "")})
        if unused:
            raise ConfigError(f"{path}: {', '.join(unused)} are not used any more. "
                              f"Put a start.sh in clients/<name>/ (docs/clients.md)")
    else:
        entries = cfg
    for e in entries:
        e = dict(e)
        if "simulator" in e:
            sims[e["simulator"]] = e
            continue
        if "client" not in e:
            raise ConfigError(f"{path}: entry needs `client` or `simulator`: {e}")
        name, nametag = e.pop("client"), e.pop("nametag", "")
        if e.get("rpc") and name not in client_names():
            clients.append(endpoint(name, e["rpc"], e))
        else:
            tag = e.get("build_args", {}).get("tag", "")
            clients.append(load_client(name, tag, nametag, e))
    return clients, sims, ref


class Simulator:
    def __init__(self, name, directory):
        self.name, self.dir = name, directory
        path = os.path.join(directory, "simulator.json")
        self.spec = read_json(path) if os.path.isfile(path) else {}

    @property
    def description(self):
        return self.spec.get("description", "") or ("from hive" if "run" not in self.spec else "")


def simulators(pattern=None):
    """Simulators whose path matches `pattern` (a regular expression, as in hive)."""
    out = []
    for base, prefix in ((os.path.join(ROOT, "simulators"), ""), (os.path.join(HIVE, "simulators"), "hive/"))[:2 if HIVE else 1]:
        for cur, dirs, files in os.walk(base):
            dirs.sort()
            if "simulator.json" in files or "Dockerfile" in files:
                out.append(Simulator(prefix + os.path.relpath(cur, base).replace(os.sep, "/"), cur))
                dirs[:] = []
    if pattern is None:
        return out
    exact = [s for s in out if s.name == pattern]
    try:
        return exact or [s for s in out if re.search(pattern, s.name)]
    except re.error as e:
        raise ConfigError(f"--sim {pattern!r}: {e}")


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}")
