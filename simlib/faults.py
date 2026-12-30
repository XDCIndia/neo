"""Random fault schedules for a BFT network: made from a seed, saved, run again, and shrunk.

    {"v": 1, "seed": 7, "faults": [{"round": 3, "seconds": 12, "op": "partition", "groups": [[0], [1, 2, 3]]},
                                   {"round": 9, "seconds": 12, "op": "pause", "node": 2}]}

`round` counts from the start of the schedule. Faults do not overlap: each one ends before the next.
"""
import itertools, random, time

SECONDS = (3, 12, 25, 45)            # less than one round timeout of 10 s, one, two, four
OPS = ("partition", "pause", "crash", "slow", "one way")


def partitions(n):
    """All ways to split n nodes into two or more groups; 14 for 4 nodes."""
    def split(items):
        if not items:
            yield []
            return
        head, rest = items[0], items[1:]
        for p in split(rest):
            yield [[head]] + p
            for i in range(len(p)):
                yield p[:i] + [[head] + p[i]] + p[i + 1:]
    return [sorted(p) for p in split(list(range(n))) if len(p) > 1]


def schedule(seed, n=4, ops=OPS):
    """One or two network faults and at most two node faults, all of the latter on one node: a
    BFT network of 4 has to survive one bad validator."""
    r = random.Random(f"neo faults 1 {seed} {n}")
    net, own, victim = [o for o in ops if o in ("partition", "slow", "one way")], [o for o in ops if o in ("pause", "crash")], r.randrange(n)
    faults = []
    for op in [r.choice(net) for _ in range(r.randint(1, 2)) if net] + [r.choice(own) for _ in range(r.randint(0, 2)) if own]:
        f = {"round": r.randint(1, 8), "seconds": r.choice(SECONDS), "op": op}
        if op == "partition":
            f["groups"] = r.choice(partitions(n))
        elif op in ("slow", "one way"):
            f["node"], f["delay"] = r.randrange(n), r.choice((0.2, 2.0, 8.0))
        else:
            f["node"] = victim
        faults.append(f)
    return {"v": 1, "seed": seed, "nodes": n, "faults": sorted(faults, key=lambda f: f["round"])}


def quorum_left(fault, n, need):
    """Can a quorum still talk during this fault?"""
    if fault["op"] == "partition":
        return max(map(len, fault["groups"])) >= need
    return n - 1 >= need


def shrink(plan, fails, runs=20):
    """Remove faults, then make them shorter, while fails(plan) stays true."""
    left, best = [runs], plan

    def ok(faults):
        left[0] -= 1
        return left[0] >= 0 and fails({**plan, "faults": faults})
    for size in range(1, len(plan["faults"])):
        hit = next((list(c) for c in itertools.combinations(plan["faults"], size) if ok(list(c))), None)
        if hit is not None:
            best = {**plan, "faults": hit}
            break
    for i, f in enumerate(best["faults"]):
        for s in SECONDS:
            if s < f["seconds"]:
                less = best["faults"][:i] + [{**f, "seconds": s}] + best["faults"][i + 1:]
                if ok(less):
                    best = {**best, "faults": less}
                    break
    return best


class Coverage:
    """What a campaign has tried, and what really happened. A fault that did nothing proves nothing."""

    def __init__(self, n=4):
        self.n, self.tried, self.events = n, set(), {}

    def add(self, fault):
        self.tried.add(str(fault["groups"]) if fault["op"] == "partition" else fault["op"])

    def count(self, stats):
        for k, v in stats.items():
            self.events[k] = self.events.get(k, 0) + v

    def text(self):
        parts = partitions(self.n)
        seen = [p for p in parts if str(p) in self.tried]
        never = [o for o in OPS if o != "partition" and o not in self.tried]
        return f"{len(seen)} of {len(parts)} partitions tried" + (f"; never tried: {', '.join(never)}" if never else "") + "; " + ", ".join(f"{k}: {v}" for k, v in self.events.items())


def liveness(final, linked, wanted, bound, clock=time.time, sleep=time.sleep, settle=60):
    """Judge progress only after the faults are over and the links are proved. Returns (grade, text).
    `final()` gives the lowest final height, `linked()` says if the planned links are there."""
    end = clock() + settle
    while not linked():
        if clock() > end:
            return "NOT TESTED", f"the nodes did not connect again within {settle}s, so nothing can be said about progress"
        sleep(1)
    start, base = clock(), final()
    while clock() - start <= bound:
        if final() >= base + wanted:
            return "PASS", f"final block {base} -> {final()} within {clock() - start:.0f}s after the repair"
        sleep(1)
    return "FAIL", f"only {final() - base} new final blocks in {bound}s after all faults ended and all links were back (final block {final()})"
