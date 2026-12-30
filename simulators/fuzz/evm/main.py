"""Random EVM programs, run by every client with eth_call and compared.

  arithmetic      the right answers come from Python, so this also works with one client
  precompiles     the same, for inputs whose answer Python can compute
  programs        everything else; two clients that differ are a finding, and the smallest
                  program that still shows the same difference is saved

Settings: cases=300 (no limit if only seconds is given), seconds=0 (no limit), first=0, replay=FILE, live=yes, batch=50 (calls in one request, 1: no batches).
For a long run: --set seconds=10800
Only clients that neo started are fuzzed. A running node needs --set live=yes: ask its owner.
"""
import concurrent.futures, contextlib, hashlib, itertools, json, statistics, time

from simlib import Fail, NotApplicable, NotTested, RPCError, Simulation, TransportError, Unclear, evmgen, post, rpc_call, wait_until
from simlib.targets import running

sim = Simulation()
SECONDS, FIRST = sim.setting("seconds", 0.0), sim.setting("first", 0)
CASES = sim.setting("cases", 1 << 40 if SECONDS else 300)
BATCH = max(1, sim.setting("batch", 50))
LIVE, REPLAY = sim.setting("live", "no") == "yes", sim.setting("replay", "")
SENDER = "0x" + hashlib.sha256(b"neo fuzz sender").hexdigest()[:40]        # nonce 0 everywhere
with open("../../features/evm/probes.json", encoding="utf-8") as f:
    PROBES = json.load(f)
OPCODES = {p["name"].split()[0]: p["code"] for p in PROBES["opcodes"]}


class Dead(Exception):
    pass


def call(code):
    return [{"from": SENDER, "gas": hex(evmgen.CALL_GAS), "data": "0x" + code.hex()}, "latest"]


def ask(node, code, wait=20):
    """The return data, or the kind of error. The words of an error differ between clients."""
    try:
        return rpc_call(node.url, "eth_call", call(code), timeout=30, tries=1)
    except RPCError as e:
        if e.no_method:
            raise
        return "timeout" if "time" in e.message.lower() else "rejected"
    except TransportError as e:
        if "HTTP 429" in str(e):                      # the client limits the rate of calls: slow down
            if not wait:
                raise
            time.sleep(1.5)
            return ask(node, code, wait - 1)
        if wait_until(lambda: node.rpc("eth_chainId"), 20):
            return "timeout" if "timed out" in str(e) else "dropped"
        raise Dead(f"{node.name} died: {e}")


def ask_many(node, codes):
    """The replies to all codes in one request. None where only a single call can tell what is going on."""
    out = [None] * len(codes)
    try:
        got = post(node.url, [{"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": call(c)} for i, c in enumerate(codes)], timeout=60, tries=1)
    except TransportError:
        return out
    for r in got if isinstance(got, list) else ():
        if isinstance(r, dict) and isinstance(r.get("id"), int) and 0 <= r["id"] < len(out):
            err = r.get("error")
            if isinstance(r.get("result"), str):
                out[r["id"]] = r["result"]
            elif isinstance(err, dict) and err.get("code") == -32000 or isinstance(err, dict) and "revert" in str(err.get("message")).lower():
                out[r["id"]] = None if "time" in str(err.get("message")).lower() else "rejected"
    return out


def suspects(nodes, cases, pool):
    """The cases on which the clients may differ. All clients work at the same time, on many cases in one request."""
    while True:
        part = list(itertools.islice(cases, BATCH))
        if not part:
            return
        if BATCH == 1:
            yield part, part
            continue
        codes = [evmgen.harness(genes) for _, genes in part]
        replies = list(pool.map(lambda n: ask_many(n, codes), nodes))
        yield part, [c for c, *got in zip(part, *replies) if None in got or any(g != got[0] for g in got)]


def words(reply):
    if not reply.startswith("0x"):
        return {"reply": reply}
    data = bytes.fromhex(reply[2:])
    if len(data) < 32 * len(evmgen.WORDS):
        return {"reply": f"{len(data)} bytes"}
    return {n: hex(int.from_bytes(data[32 * i:32 * i + 32], "big")) for i, n in enumerate(evmgen.WORDS)}


def compare(nodes, genes):
    """None, or what differs: (names of the words, which clients agree with each other)."""
    code = evmgen.harness(genes)
    got = [words(ask(n, code)) for n in nodes]
    if any(g.get("reply") == "timeout" for g in got) or all("reply" in g for g in got):
        return None                                  # slow, or refused by all: says nothing
    if all(g == got[0] for g in got):
        return None
    names = sorted({k for g in got for k in g if any(x.get(k) != g[k] for x in got)})
    groups = [min(j for j, x in enumerate(got) if x == g) for g in got]
    return tuple(names), tuple(groups)


def features(nodes):
    """What every client can do: programs use nothing else, or each case would find the same gap."""
    def has(node, code, tx=None):
        try:
            return node.rpc("eth_call", tx or {"data": code}, "latest") not in (None, "0x")
        except RPCError:
            return False
    ops = [o for o in evmgen.FORK_OPS if all(has(n, OPCODES.get(o, "0x0c")) for n in nodes)]
    pre = {p["address"]: p["input"] for p in PROBES["precompiles"] if int(p["address"], 16) > 9
           and all(has(n, "", {"to": p["address"], "data": p["input"]}) for n in nodes)}
    return ops, pre


def oracle(node, only, ops, pre):
    """One client against the answers of Python."""
    end, wrong, done = time.time() + (SECONDS or 1e9), [], 0
    for i in range(FIRST, FIRST + CASES):
        if time.time() > end:
            break
        g = evmgen.Gen(sim.seed, i, ops, pre)
        for turn in range(1 if only != "math" else 16):
            gene = g.math(16 * i + turn) if only == "math" else next((x for x in (g.precompile() for _ in range(40)) if "returns" in x), None)
            if not gene:
                continue
            done += 1
            if only == "math":
                want = int(gene["want"], 16)
                code = evmgen.assemble([gene, {"ops": [["PUSH", 32], "MSTORE", ["PUSH", 64], ["PUSH", 0], "RETURN"], "out": 0}])
                right = "0x%0128x" % want              # a word of zeros first: this is the code of a contract, and may not start with 0xEF
            else:
                at = 0x1000
                code = evmgen.assemble([gene, {"ops": ["RETURNDATASIZE", ["PUSH", 0], ["PUSH", at], "RETURNDATACOPY", "RETURNDATASIZE", ["PUSH", 1], "ADD", ["PUSH", at - 1], "RETURN"], "out": 0}])
                right = "0x00" + gene["returns"]
            got = ask(node, code)
            if got != right:
                wrong.append((i, gene, right, got))
        if len(wrong) >= 5:
            break
    if wrong:
        i, gene, right, got = min(wrong, key=lambda w: len(w[1]["ops"]))
        path = sim.save(f"fuzz-{only}-{node.name}.json", [{"case": i, "gene": g, "right": r, "got": x} for i, g, r, x in wrong])
        raise Fail(f"{len(wrong)} of {done} answers are wrong. Seed {sim.seed}, case {i}:\n{evmgen.text([gene])}\nright {right}\ngot   {got}\nsaved: {path}")
    return f"{done} answers are right, seed {sim.seed}, cases {FIRST} to {i}"


GAS_ONLY = ("gas",)


def gas_rules(nodes, ops, pre, state):
    """One program for each kind of gene. Clients on different forks price some things differently;
    that is one finding, not one for each program."""
    seen, odd = {}, []
    for i in range(60):
        for g in evmgen.Gen("gas", i, ops, pre).genes():
            seen.setdefault(g["kind"], []).append(g)
    for kind, genes in sorted(seen.items()):
        if any((compare(nodes, [g]) or [()])[0] == GAS_ONLY for g in genes[:3]):
            odd.append(kind)
    state["odd"] = set(odd)
    if odd:
        raise Unclear(f"the clients charge different gas for: {', '.join(odd)}. Expected if they are on different forks, else a "
                      f"consensus bug. Programs below do not use them")
    return f"the same gas for {len(seen)} kinds of code"


def without(genes, odd):
    """The program without the kinds of code that the clients price differently: another price can turn
    success into "out of gas", so ignoring the gas alone is not enough."""
    return [{**g, "child": without(g["child"], odd)} if g.get("child") is not None else g for g in genes if g["kind"] not in odd]


def programs(nodes, ops, pre, state):
    if len(nodes) < 2:
        raise NotApplicable("needs two clients")
    if "odd" not in state and not REPLAY:          # --sim.limit left that check out, but its answer is needed here
        with contextlib.suppress(Unclear):
            gas_rules(nodes, ops, pre, state)
    if REPLAY:
        with open(REPLAY, encoding="utf-8") as f:
            cases = [(-1, json.load(f)["genes"])]
    else:
        cases = ((i, without(evmgen.Gen(sim.seed, i, ops, pre).genes(), state.get("odd", ()))) for i in range(FIRST, FIRST + CASES))
    end, found, done = time.time() + (SECONDS or 1e9), {}, 0
    started, pool = time.time(), concurrent.futures.ThreadPoolExecutor(len(nodes))
    todo = ((n, case) for part, odd in suspects(nodes, iter(cases), pool) for n, case in [(len(part), None), *((0, c) for c in odd)])
    for n, case in todo:
        if time.time() > end or len(found) >= 5:
            break
        done += n
        if not case:
            continue
        i, genes = case
        try:
            diff = compare(nodes, genes)
            if not diff or compare(nodes, genes) != diff:      # must happen twice
                continue
            small = evmgen.shrink(genes, lambda g: compare(nodes, g) == diff)
        except Dead as e:
            path = sim.save(f"fuzz-crash-{sim.seed}-{i}.json", {"seed": sim.seed, "case": i, "genes": genes})
            raise Fail(f"{e}\nSeed {sim.seed}, case {i}. saved: {path}")
        key = diff, tuple(sorted(evmgen.kinds(small)))
        if key in found:
            continue
        found[key] = 1
        report(nodes, i, genes, small, diff)
    pool.shutdown()
    state["done"], rate = done, done / max(0.001, time.time() - started)
    if found:
        raise Fail(f"{len(found)} different findings in {done} programs, seed {sim.seed}; each has a check of its own")
    return f"{done} programs gave the same result ({rate:.0f} in a second), seed {sim.seed}, cases from {FIRST}; opcodes of newer forks: {', '.join(ops) or 'none'}; {len(pre)} newer precompiles"


def report(nodes, i, genes, small, diff):
    def fail():
        code = evmgen.harness(small)
        replies = {n.name: words(ask(n, code)) for n in nodes}
        name = f"fuzz-{hashlib.sha256(json.dumps(small).encode()).hexdigest()[:12]}.json"
        path = sim.save(name, {"version": evmgen.VERSION, "seed": sim.seed, "case": i, "genes": small, "original": genes, "call": "0x" + code.hex(),
                               "from": SENDER, "gas": evmgen.CALL_GAS, "clients": {n.name: n.type.version for n in nodes}, "replies": replies})
        lines = [f"  {k}: " + ", ".join(f"{n} {r.get(k, r.get('reply'))}" for n, r in replies.items()) for k in diff[0]]
        raise Fail("the clients differ in " + ", ".join(diff[0]) + "\n" + "\n".join(lines) + f"\nSmallest program ({len(genes)} genes before):\n"
                   + evmgen.text(small) + f"\nseed {sim.seed}, case {i}. saved: {path}\nrun again with --set replay={path}")
    suite.check(nodes, "programs differ: " + ", ".join(sorted(evmgen.kinds(small))) + f" [{', '.join(diff[0])}]", fail, "finding")


def speed(nodes, ops, pre):
    """A program that is slow on one client only may be a way to stall it."""
    slow = []
    for i in range(FIRST, FIRST + min(CASES, 60)):
        code, took = evmgen.harness(evmgen.Gen(sim.seed, i, ops, pre).genes()), []
        def once(n):
            for _ in range(20):
                t = time.time()
                try:
                    ask(n, code, 0)
                    return time.time() - t
                except TransportError:              # its rate limit: the wait is not the time of the program
                    time.sleep(1.5)
            raise Unclear(f"{n.name} refuses too many calls")
        took = [once(n) for n in nodes]
        for n, t in zip(nodes, took):
            others = [x for m, x in zip(nodes, took) if m is not n]
            if t > 1 and t > 10 * statistics.median(others) and min(once(n) for _ in range(3)) > 1:
                slow.append(f"{n.name}: {t:.1f}s for case {i}, others {statistics.median(others):.2f}s")
    if slow:
        raise Fail("; ".join(slow[:5]))
    return "no program was much slower on one client"


def main():
    global suite
    with sim.suite("fuzz-evm", "Random EVM programs. A FAIL of two clients does not say which one is wrong; arithmetic and precompiles do.") as suite:
        types = [c for c in sim.clients("eth1") if LIVE or not c.has("live")]
        with contextlib.ExitStack() as stack:
            nodes = []
            for c in types:
                with contextlib.suppress(Exception):       # its launch test holds the reason
                    nodes.append(stack.enter_context(running(suite, c)))
            if not nodes:
                t = suite.start_test("fuzz")
                return suite.end_test(t, "NOT TESTED", "no client to fuzz. Running nodes need --set live=yes")
            sim.each(nodes, lambda n: [suite.check(n, name, lambda: oracle(n, kind, *features([n])), "answers")
                                       for name, kind in (("arithmetic", "math"), ("precompiles", "precompile"))])
            if len(nodes) > 1:
                ops, pre, state = *features(nodes), {}
                suite.check(nodes, "gas rules", lambda: gas_rules(nodes, ops, pre, state), "programs")
                suite.check(nodes, "programs", lambda: programs(nodes, ops, pre, state), "programs")
                suite.check(nodes, "speed", lambda: speed(nodes, ops, pre), "programs")


main()
