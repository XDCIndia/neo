"""Describes and starts a private XDPoS network.

    {"period": 1, "participants": [{"client": "xdc", "role": "validator", "count": 3}, {"client": "xone", "role": "validator"}],
     "matrix": {"client": ["xdc", "xone"], "role": ["follower"], "count": [1]}}

`matrix` adds one participant for each combination of its lists. Give the file with --set network=FILE.
"""
import itertools, json

from . import NotTested, chains
from .history import quorum
from .targets import validator_env

ROLES = ("validator", "follower")
KEYS = {"client", "role", "count", "env", "late"}
TOP = {"period", "timeout", "participants", "matrix"}


def expand(spec):
    """The nodes to start, validators first. Raises ValueError with every mistake it finds."""
    bad = [f"unknown name {k!r}; known are {', '.join(sorted(TOP))}" for k in set(spec) - TOP]
    parts = list(spec.get("participants", []))
    m = spec.get("matrix") or {}
    if m:
        parts += [dict(zip(m, combo)) for combo in itertools.product(*(v if isinstance(v, list) else [v] for v in m.values()))]
    out = []
    for i, p in enumerate(parts):
        p = {"role": "follower", "count": 1, "env": {}, "late": 0, **p}
        bad += [f"participant {i}: unknown name {k!r}; known are {', '.join(sorted(KEYS))}" for k in set(p) - KEYS]
        if "client" not in p:
            bad.append(f"participant {i} has no client")
        if p["role"] not in ROLES:
            bad.append(f"participant {i}: role {p['role']!r} is not one of {', '.join(ROLES)}")
        if not isinstance(p["count"], int) or p["count"] < 0:
            bad.append(f"participant {i}: bad count {p['count']!r}")
            continue
        out += [{k: p.get(k) for k in ("client", "role", "env", "late")} for _ in range(p["count"])]
    if not any(p["role"] == "validator" for p in out):
        bad.append("no validator")
    if bad:
        raise ValueError("; ".join(sorted(bad)))
    return sorted(out, key=lambda p: p["role"] != "validator")


def default(clients):
    """Three `xdc` validators and one of another client that can validate; the rest follow."""
    ref = next((c for c in clients if c.base == "xdc"), None)
    if not ref:
        raise NotTested("needs the client `xdc` in this run")
    fourth = next((c for c in clients if c is not ref and c.has("xdpos-validator")), ref)
    return {"participants": [{"client": ref.name, "role": "validator", "count": 3}, {"client": fourth.name, "role": "validator"}]
            + [{"client": c.name} for c in clients if c not in (ref, fourth)]}


class Network:
    """Started nodes. `vals` are the validators in the order of `keys`."""

    def __init__(self, sim, group, chain_id, spec=None):
        types = {c.name: c for c in sim.clients("xdpos", "launch")}
        path = sim.setting("network", "")
        if path:
            with open(path, encoding="utf-8") as f:
                spec = json.load(f)
        spec = spec or default(list(types.values()))
        self.plan = expand(spec)
        missing = {p["client"] for p in self.plan} - set(types)
        if missing:
            raise NotTested(f"the network needs clients that are not in this run: {', '.join(sorted(missing))}")
        self.group, self.types, self.chain_id = group, types, chain_id
        self.keys = chains.validator_keys(sum(p["role"] == "validator" for p in self.plan))
        self.committee = [chains.address(k) for k in self.keys]
        self.need = quorum(len(self.keys))
        self.files = {"/genesis.json": chains.xdpos_genesis(self.keys, chain_id, period=spec.get("period", 1), timeout=spec.get("timeout", 10), switch=0, step=2)}
        now = [(p, k) for p, k in itertools.zip_longest(self.plan, self.keys) if not p["late"]]
        nodes = group.start_all([self.how(*x) for x in now])
        self.vals, self.follow = nodes[:len(self.keys)], nodes[len(self.keys):]
        self.late = [p for p in self.plan[len(self.keys):] if p["late"]]

    def start(self, p, key=None):
        """One more node. A key that a validator already has makes a twin."""
        return self.group.start(*self.how(p, key))

    def how(self, p, key=None):
        env = validator_env(key, self.chain_id) if key else {"HIVE_NETWORK_ID": str(self.chain_id)}
        return self.types[p["client"]], self.files, {**env, **p["env"]}

    def label(self, i):
        return f"{'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[i % 26]} ({self.vals[i].name})"
