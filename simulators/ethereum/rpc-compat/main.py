"""The tests/ folder of ethereum/execution-apis: a chain, and calls with their right answers.

    python3 neo.py --sim ethereum/rpc-compat --client go-ethereum --set tests=$(python3 neo.py fixtures rpc)

A test marked `speconly` has no fixed answer: only its form is checked, against openrpc.json. An answer
without a form in the specification only has to exist.
"""
import json, os

from simlib import Fail, NotTested, RPCError, Simulation, Unclear, chains, post, schema, wait_until

sim = Simulation()
ROOT = sim.setting("tests", "")


def read(path):
    """[(request, answer)], only the form counts?, has a program that judges the answer?"""
    calls, loose, ask, script = [], False, None, False
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("//"):
                loose |= line[2:].strip().startswith("speconly")
            elif line.startswith(">>"):
                ask = json.loads(line[2:])
            elif line.startswith("<<"):
                calls.append((ask, json.loads(line[2:])))
            elif line:
                script = True
    return calls, loose, script


def differ(want, got, at="result"):
    """The places where two answers differ. The text of an error is free, also inside a result."""
    if isinstance(want, dict) and isinstance(got, dict):
        if at.endswith(".error"):
            want, got = ({k: v for k, v in x.items() if k not in ("message", "data")} for x in (want, got))
        return [d for k in sorted(set(want) | set(got)) for d in
                ([f"{at}.{k} is missing"] if k not in got else [f"{at}.{k} is extra: {json.dumps(got[k])[:80]}"] if k not in want else differ(want[k], got[k], f"{at}.{k}"))]
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [d for i, (a, b) in enumerate(zip(want, got)) for d in differ(a, b, f"{at}[{i}]")]
    same = want == got and type(want) is type(got)
    return [] if same else [f"{at} is {json.dumps(got)[:120]}, expected {json.dumps(want)[:120]}"]


def judge(ask, want, got, loose, forms, doc):
    if "error" in want or "error" in got:
        if "error" not in got:
            raise Fail(f"expected an error ({want['error']}), got {json.dumps(got.get('result'))[:300]}")
        err = RPCError(ask["method"], got["error"])
        if err.no_method and (want.get("error") or {}).get("code") != -32601:
            raise err
        if "error" not in want:
            raise Fail(f"{err}. Expected {json.dumps(want['result'])[:300]}")
        return f"error, as expected: {err}"                      # texts and most codes are free
    bad = [] if loose else differ(want["result"], got.get("result"))
    form = forms.get(ask["method"])
    if loose and form is not None:
        bad = schema.errors(got.get("result"), form, doc)
    if bad:
        raise Fail(f"{len(bad)} differences:\n" + "\n".join(bad[:12]))
    if loose and form is None:
        return f"an answer; the specification has no form for {ask['method']}"
    return "the form is right" if loose else "the same answer"


def run(node, calls, loose, script, forms, doc):
    out = [judge(a, w, post(node.url, a), loose, forms, doc) for a, w in calls]
    if script:
        raise NotTested("a JavaScript program in the test judges this answer, and neo cannot run it: use --hive DIR --sim hive/ethereum/rpc-compat")
    return out[-1]


def test(ctype):
    load = lambda n: json.load(open(os.path.join(ROOT, n), encoding="utf-8"))
    with open(os.path.join(ROOT, "chain.rlp"), "rb") as f:
        files = {"/genesis.json": load("genesis.json"), "/chain.rlp": f.read(), **chains.JWT_FILE}
    # The answers of eth_simulateV1 contain the gas cap of the client that made them: 50 million.
    env = {"HIVE_TARGET_GAS_LIMIT": "60000000", "HIVE_RPC_GASCAP": "50000000", **load("forkenv.json"), "HIVE_NODETYPE": "archive"}
    fcu, doc = load("headfcu.json"), load("openrpc.json") if os.path.exists(os.path.join(ROOT, "openrpc.json")) else {"methods": []}
    forms = schema.results(doc)
    with suite.client(ctype, files, env) as node:
        want = fcu["params"][0]["headBlockHash"]

        def ready():
            node.engine(fcu["method"], *fcu["params"], secret=chains.JWT)
            if not wait_until(lambda: node.block()["hash"] == want, 20):
                raise Unclear(f"the head is {node.head()} {node.block()['hash']}, the tests need {want}")
            return f"head {node.head()}"
        if suite.check(node, "chain is loaded", ready, "chain") != "PASS" and sim.wanted("rpc-compat", "chain is loaded"):
            return
        for method in sorted(os.listdir(ROOT)):
            folder = os.path.join(ROOT, method)
            for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
                if name.endswith(".io"):
                    calls, loose, script = read(os.path.join(folder, name))
                    first = calls[0][0]
                    suite.check(node, f"{method}/{name[:-3]}", lambda: run(node, calls, loose, script, forms, doc), method,
                                repro=node.curl(first["method"], *first.get("params", [])) if len(json.dumps(first)) < 1500 else "")


with sim.suite("rpc-compat", "Official RPC tests of ethereum/execution-apis.") as suite:
    types = sim.clients("engine", "launch")
    if ROOT:
        sim.each(types, test)
    elif types:
        suite.end_test(suite.start_test("tests"), "NOT TESTED", "give the official tests: --set tests=FOLDER, where `neo fixtures rpc` prints the folder")
