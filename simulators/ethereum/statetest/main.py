"""Official state tests (execution-spec-tests `state_tests`). The client's statetest.sh
runs one file; this simulator walks the files and reports one result for each folder.
"""
import json, os, time

from simlib import Fail, NotTested, Simulation, TransportError, Unclear, chains

sim = Simulation()
ROOT = os.environ.get("NEO_FIXTURES", "")
SECONDS = float(os.environ.get("NEO_STATETEST_SECONDS", "25"))      # for each folder; 0 is no limit


def folders():
    """fork/eip folders, each with its test files."""
    out = {}
    for cur, dirs, files in os.walk(ROOT):
        dirs.sort()
        js = sorted(os.path.join(cur, f) for f in files if f.endswith(".json"))
        if js:
            parts = os.path.relpath(cur, ROOT).split(os.sep)
            out.setdefault("/".join(parts[:3]), []).extend(js)
    return out


def run(node, files):
    end, done, cases, bad = time.time() + SECONDS, 0, 0, []
    for f in files:
        if SECONDS and time.time() > end:
            break
        r = node.execute("statetest.sh", f)
        text = r["stdout"]
        try:
            rows = json.loads(text[text.index("["):text.rindex("]") + 1])
        except ValueError:
            raise Unclear(f"{f}: no result list; exit code {r['exitCode']}: {(text + r['stderr'])[-400:]}")
        cases += len(rows)
        bad += [f"{x.get('name')} [{x.get('fork')}]: {x.get('error')}" for x in rows if not x.get("pass")]
        done += 1
    note = f"{cases} cases in {done} of {len(files)} files" + ("" if done == len(files) else f" (stopped after {SECONDS:.0f}s)")
    if bad:
        raise Fail(f"{len(bad)} of {note} failed\n" + "\n".join(bad[:20]))
    if not cases:
        raise Unclear("no test case ran")
    return note


def missing():
    raise NotTested("give --fixtures, the state_tests folder of an execution-spec-tests release")


def test(ctype):
    # The runner is a command, not a node. The node only gives it a place to run.
    genesis = chains.xdpos_genesis(chains.validator_keys()) if ctype.has("xdpos") else chains.ethereum_genesis()
    with suite.client(ctype, {"/genesis.json": genesis}) as node:
        if not ROOT:
            suite.check(node, "state tests", missing)
        for name, files in (folders() if ROOT else {}).items():
            suite.check(node, name, lambda: run(node, files))


with sim.suite("statetest", "Official Ethereum state tests.") as suite:
    sim.each(sim.clients("statetest", "launch"), test)
