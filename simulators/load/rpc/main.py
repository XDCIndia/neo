"""RPC calls at fixed rates. The time of a request counts from when it was due, so a queue is visible,
and nothing is retried, so a failure is visible too.

Settings: rates=1,4,16,64  seconds=8  methods=a,b  max_p99=0 (ms; 0 is no limit)  live=yes.
A client is wrong only if replies are wrong or the limit is passed: speed alone is not a FAIL.
Running nodes belong to others: they are left out unless --set live=yes, and then get 4 calls a second at most.
"""
import http.client, json, queue, random, threading, time, urllib.parse

from simlib import Fail, Simulation, Unclear
from simlib.targets import running

sim = Simulation()
RATES = [float(x) for x in sim.setting("rates", "1,4,16,64").split(",")]
SECONDS, LIMIT, LIVE = sim.setting("seconds", 8.0), sim.setting("max_p99", 0.0), sim.setting("live", "no") == "yes"
METHODS = {
    "eth_blockNumber": lambda r, top: [],
    "eth_getBalance": lambda r, top: ["0x%040x" % r.getrandbits(160), "latest"],
    "eth_getBlockByNumber": lambda r, top: [hex(r.randrange(top + 1)), True],
    "eth_call": lambda r, top: [{"data": "0x600160005260206000f3"}, "latest"],
    "eth_getLogs": lambda r, top: [{"fromBlock": hex(max(0, top - r.randrange(50))), "toBlock": hex(top)}]}
WANTED = [m for m in sim.setting("methods", ",".join(METHODS)).split(",")]


def percentile(sorted_, p):
    return sorted_[min(len(sorted_) - 1, int(len(sorted_) * p / 100))]


def fire(url, method, make, rate, seconds, top, workers=32):
    """Plan every request first, then send them on time over open connections."""
    u, r = urllib.parse.urlsplit(url), random.Random(f"{sim.seed} {method} {rate}")
    jobs, out, start = queue.Queue(), [], time.time() + 0.1
    count = max(1, int(rate * seconds))
    for i in range(count):
        jobs.put((start + i / rate, json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": make(r, top)})))

    def work():
        new = lambda: (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.netloc, timeout=10)
        c = new()
        while True:
            try:
                due, body = jobs.get_nowait()
            except queue.Empty:
                return c.close()
            wait = due - time.time()
            if wait > 0:
                time.sleep(wait)
            sent, err = time.time(), ""
            try:
                c.request("POST", (u.path or "/") + ("?" + u.query if u.query else ""), body, {"content-type": "application/json"})
                reply = c.getresponse()
                text = reply.read()
                if reply.status != 200:
                    err = f"HTTP {reply.status}"
                else:
                    doc = json.loads(text)
                    err = "RPC error" if doc.get("error") else "no result" if doc.get("result") is None else ""
            except ValueError:
                err = "not JSON"
            except (OSError, http.client.HTTPException) as e:
                err, c = type(e).__name__, new()
            out.append((time.time() - due, sent - due, err))
    threads = [threading.Thread(target=work, daemon=True) for _ in range(min(workers, count))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(seconds + 40)
    took = time.time() - start
    times, bad = sorted(x[0] * 1000 for x in out), [x[2] for x in out if x[2]]
    return {"rate": rate, "sent": len(out), "success": round(1 - len(bad) / len(out), 4), "per second": round(len(out) / took, 1),
            **{f"p{p}": round(percentile(times, p), 1) for p in (50, 90, 95, 99)}, "max": round(times[-1], 1), "errors": {e: bad.count(e) for e in set(bad)}}


def measure(node, method, rates):
    make = METHODS[method]
    top = node.head()
    node.rpc(method, *make(random.Random(0), top))            # a method that is missing ends here
    fire(node.url, method, make, min(rates[-1], 8), 1, top)       # warm up, not counted
    rows = [fire(node.url, method, make, r, SECONDS, top) for r in rates]
    table = "\n".join(f"{r['rate']:g}/s: success {r['success']:.1%}, p50 {r['p50']} ms, p90 {r['p90']}, p95 {r['p95']}, p99 {r['p99']}, max {r['max']}" + (f", {r['errors']}" if r["errors"] else "") for r in rows)
    path = sim.save(f"load-rpc-{node.name}-{method}.json", rows)
    wrong = {e for r in rows for e in r["errors"]} & {"not JSON", "no result"}
    if wrong:
        raise Fail(f"wrong replies under load: {', '.join(sorted(wrong))}\n{table}\nsaved: {path}")
    if LIMIT and any(r["p99"] > LIMIT for r in rows):
        raise Fail(f"p99 is above {LIMIT:g} ms\n{table}\nsaved: {path}")
    if any(r["errors"] for r in rows):
        raise Unclear(f"some calls failed\n{table}\nsaved: {path}")
    return f"{table}\nsaved: {path}"


def test(ctype):
    if ctype.has("live") and not LIVE:
        return
    with running(suite, ctype) as node:
        rates = [r for r in RATES if r <= 4] or [1.0] if ctype.has("live") else RATES
        for m in WANTED:
            if m not in METHODS:
                raise ValueError(f"no call for {m}; known are {', '.join(METHODS)}")
            suite.check(node, m, lambda: measure(node, m, rates), "speed")


with sim.suite("load-rpc", "Response times at rising request rates. Compare clients on one machine only.") as suite:
    for c in sim.clients("eth1"):                  # one at a time, or they slow each other down
        sim.each([c], test)
