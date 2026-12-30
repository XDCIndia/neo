"""What the nodes of an XDPoS network said over time, and the safety rules that the record must obey.

A Watcher writes events; check() judges a finished record. It knows nothing of nodes, so the
self-tests give it false records. The final state of a chain is not enough: a key that signed two
blocks in one round, or a final block that was replaced, is no longer visible at the end.

Events: {"t", "node", "ev": "block", "n", "hash", "parent", "round", "miner", "qc": {"round", "n", "hash", "signers"}}
        {"t", "node", "ev": "final", "n", "hash"}   {"t", "node", "ev": "vote", "round", "hash", "signer"}
        {"t", "node", "ev": "fault" | "restart", ...}
"""
import math, threading, time

from . import Outcome, RPCError, TransportError, num
from .xdpos import Certificate, addr, field, final_block

RULES = {"final block replaced": "Every node has the same final block at each height, for all time",
         "final block went back": "The final height of a running node never goes down",
         "two blocks in one round": "A validator makes at most one block in a round",
         "two votes in one round": "A validator votes for at most one block in a round",
         "two certificates in one round": "At most one block in a round gets a quorum certificate",
         "bad certificate": "A certificate has enough different signers, all from the committee"}


def quorum(n, threshold=0.667):
    return math.ceil(n * threshold - 1e-9)


def check(events, committee, need=None):
    """[{"rule", "who", "text"}]. `who` has the keys to blame, where a rule can name them."""
    committee, out, said = {a.lower() for a in committee}, [], set()
    need = need or quorum(len(committee))
    final, top, blocks, votes, certs = {}, {}, {}, {}, {}
    parent = {e["hash"]: e["parent"] for e in events if e["ev"] == "block"}

    def bad(rule, key, text, who=()):
        if (rule, key) not in said:
            said.add((rule, key))
            out.append({"rule": rule, "who": sorted(who), "text": text})

    def vote(signer, rnd, h, node):
        first = votes.setdefault((signer, rnd), (h, node))
        if first[0] != h:
            bad("two votes in one round", (signer, rnd), f"{signer} voted in round {rnd} for {first[0]} (seen by {first[1]}) and {h} (seen by {node})", [signer])

    for e in events:
        node, ev = e["node"], e["ev"]
        if ev == "restart":
            top.pop(node, None)               # it may have lost its last steps, but no block may change
        elif ev == "final":
            n, h = e["n"], e["hash"]
            while h:                          # a final block makes its parents final: two branches may never show the same height
                new = n not in final
                first = final.setdefault(n, (h, node, e["t"]))
                if first[0] != h:
                    bad("final block replaced", "chain", f"block {n} is final as {first[0]} on {first[1]} (at {first[2]:.0f}s) and as {h} on {node} (at {e['t']:.0f}s)")
                if not new:
                    break
                n, h = n - 1, parent.get(h)
            if e["n"] < top.get(node, 0):
                bad("final block went back", node, f"{node}: final block {top[node]}, later {e['n']}")
            top[node] = max(e["n"], top.get(node, 0))
        elif ev == "vote":
            vote(e["signer"], e["round"], e["hash"], node)
        elif ev == "block" and e.get("round") is not None:
            first = blocks.setdefault((e["miner"], e["round"]), (e["hash"], node))
            if first[0] != e["hash"]:
                bad("two blocks in one round", (e["miner"], e["round"]), f"{e['miner']} made {first[0]} (on {first[1]}) and {e['hash']} (on {node}) in round {e['round']}", [e["miner"]])
            qc = e.get("qc")
            if not qc or not qc["signers"]:
                continue                      # the first V2 block has no certificate: nobody votes on V1 blocks
            who = set(qc["signers"])
            if len(who & committee) < need or who - committee or qc["hash"] != e["parent"]:
                bad("bad certificate", e["hash"], f"block {e['n']} on {node} has a certificate of {len(who & committee)} committee members ({need} needed), "
                    f"{len(who - committee)} others, for {qc['hash']}; its parent is {e['parent']}")
            first = certs.setdefault(qc["round"], (qc["hash"], who))
            if first[0] != qc["hash"]:
                bad("two certificates in one round", qc["round"], f"round {qc['round']}: certificates for {first[0]} and {qc['hash']}; {len(first[1] & who)} keys signed both", first[1] & who)
            for s in who:
                vote(s, qc["round"], qc["hash"], node)
    return out


class Watcher:
    """Polls every node in a thread of its own. What happens between two polls can be missed, so
    no violation means that none was seen."""

    def __init__(self, nodes, names=None, step=0.4):
        self.nodes, self.step = nodes, step
        self.names = names or [f"{n.name}/{i}" for i, n in enumerate(nodes)]
        self.events, self.lock, self.start = [], threading.Lock(), time.time()
        self.seen = [set() for _ in nodes]
        self.cache, self.round, self.done, self.threads = {}, 0, threading.Event(), []

    def add(self, node, ev, **more):
        with self.lock:
            self.events.append({"t": round(time.time() - self.start, 2), "node": node, "ev": ev, **more})

    def __enter__(self):
        for i in range(len(self.nodes)):
            t = threading.Thread(target=self.loop, args=(i,), daemon=True)
            t.start()
            self.threads.append(t)
        return self

    def __exit__(self, *a):
        self.done.set()
        for t in self.threads:
            t.join(10)

    def loop(self, i):
        node, name, last, votes = self.nodes[i], self.names[i], None, set()
        ask = lambda *a: node.rpc(*a, timeout=4, tries=1)
        while not self.done.wait(self.step):
            try:
                b = ask("eth_getBlockByNumber", "latest", False)
                self.block(ask, i, name, b)
                f = ask("XDPoS_getV2BlockByNumber", "committed")
                f = final_block(f)
                if f and f != last:
                    last = f
                    self.add(name, "final", n=f[0], hash=f[1])
                pool = ask("XDPoS_getLatestPoolStatus")
                for key, who in (pool.get("vote") or {}).items():
                    part = key.split(":")            # round:gap:number:hash
                    for s in (who.get("CurrentSigners") or []) if len(part) == 4 else []:
                        v = int(part[0]), part[3].lower(), addr(s)
                        if v not in votes:
                            votes.add(v)
                            self.add(name, "vote", round=v[0], hash=v[1], signer=v[2])
            except (RPCError, TransportError, Outcome, KeyError, ValueError, TypeError, AttributeError):
                continue                             # stopped, or still starting

    def block(self, ask, i, name, b):
        """This block and all its parents that are new for this node, oldest first."""
        new = []
        while b and b["hash"] not in self.seen[i] and num(b["number"]) and len(new) < 200:
            new.append(b)
            if not self.seen[i] and len(new) >= 5:
                break                                # no need for the past of a node that was here before us
            b = ask("eth_getBlockByHash", b["parentHash"], False)
        for b in reversed(new):
            with self.lock:
                facts = self.cache.get(b["hash"])
            if facts is None:
                facts = {"n": num(b["number"]), "hash": b["hash"].lower(), "parent": b["parentHash"].lower(), "miner": addr(b["miner"])}
                try:
                    c = Certificate(b)
                    facts.update(round=c.block_round, qc={"round": c.round, "n": c.number, "hash": c.hash, "signers": [s for s in c.signers()]})
                    facts["qc"]["signers"] = [s or "invalid signature" for s in facts["qc"]["signers"]]
                    self.round = max(self.round, c.block_round)
                except ValueError:
                    pass                             # a V1 block
                self.cache[b["hash"]] = facts
            self.seen[i].add(b["hash"])
            self.add(name, "block", **facts)

    def final(self):
        """Newest final height that was seen, for each node."""
        out = dict.fromkeys(self.names, 0)
        with self.lock:
            for e in self.events:
                if e["ev"] == "final":
                    out[e["node"]] = e["n"]
        return out

    def stats(self):
        with self.lock:
            ev = list(self.events)
        rounds = {e["round"]: e["n"] for e in ev if e["ev"] == "block" and e.get("round") is not None}
        by_n = {}
        for e in ev:
            if e["ev"] == "block":
                by_n.setdefault(e["n"], set()).add(e["hash"])
        r = sorted(rounds)
        return {"events": len(ev), "blocks": len({e["hash"] for e in ev if e["ev"] == "block"}), "rounds without a block": (r[-1] - r[0] + 1 - len(r)) if r else 0,
                "heights with two blocks": sum(len(v) > 1 for v in by_n.values()), "votes": sum(e["ev"] == "vote" for e in ev)}
