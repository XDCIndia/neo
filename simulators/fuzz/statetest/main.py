"""Random state tests: one transaction on a random state, run by two EVMs without a node around them.
They must agree on the state root, the logs, the gas, the output and the way it ended.

Thousands of cases in a second, where `fuzz/evm` has to go through the RPC. The work is done by
tools/evmdiff, which needs Go 1.25 (an older Go fetches it). go-ethereum is always one of the two. The other is

  xdc         the EVM of XDPoSChain, as a library
  xone ...    any local client with the role `statetest`, through its own command
  revm        the EVM of reth, if --set revme=PATH says where `revme` is (cargo install revme --locked)

go-ethereum and xdc are the versions in tools/evmdiff/*/go.mod, NOT the client that --client names.
To test a source tree of your own: --set geth-src=DIR, --set xdc-src=DIR (then it needs no xdc in --client).

Settings: seconds=20 for each pair, cases (no limit), first=0, lanes (half of the processors), forks=Cancun,Prague,Osaka.
"""
import json, os, re, shlex, shutil, subprocess, tempfile

from simlib import Fail, NotTested, Simulation, Unclear, grade

sim = Simulation()
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools", "evmdiff")
SECONDS, FIRST, CASES = sim.setting("seconds", 20.0), sim.setting("first", 0), sim.setting("cases", 1 << 40)
FORKS, LANES = sim.setting("forks", "Cancun,Prague,Osaka"), sim.setting("lanes", max(1, (os.cpu_count() or 2) // 2))
MODULES = {"geth": "github.com/ethereum/go-ethereum", "xdc": "github.com/XinFinOrg/XDPoSChain"}


def full(path):
    """Paths are meant from where neo was started; the simulator runs in its own folder."""
    return os.path.normpath(os.path.join(os.environ.get("PWD") or "", os.path.expanduser(path)))


def go(folder, *args):
    p = subprocess.run(["go", *args], cwd=folder, capture_output=True, text=True, timeout=1500)
    if p.returncode:
        raise Unclear(f"go {' '.join(args)}: {(p.stderr or p.stdout)[-1500:]}")
    return p.stdout


def build(work):
    """The tool, in a copy, so that a source tree of the user does not change the files of neo."""
    if not shutil.which("go"):
        raise NotTested("needs Go, to build tools/evmdiff")
    shutil.copytree(TOOL, work, ignore=shutil.ignore_patterns("bin"), dirs_exist_ok=True)
    go(work, "build", "-o", "evmdiff", ".")


def worker(work, name):
    """Builds the worker. Returns its path and what it was made from."""
    folder, src = os.path.join(work, name), sim.setting(name + "-src", "")
    if src:
        src = full(src)
        go(folder, "mod", "edit", f"-replace={MODULES[name]}={src}")
        go(folder, "mod", "tidy")
    go(folder, "build", "-o", "worker", ".")
    with open(os.path.join(folder, "go.mod"), encoding="utf-8") as f:
        version = re.search(re.escape(MODULES[name]) + r" (v\S+)", f.read()).group(1)
    return os.path.join(folder, "worker"), "your source tree" if src else version


def others(types):
    """(name, function that gives the arguments and the version) for each EVM to compare with go-ethereum's."""
    def xdc(work):
        path, version = worker(work, "xdc")
        return ["-late-eip2028", "-worker", f"xdc={path}"], version

    def own(c):
        def f(work):
            if not c.statetest:
                raise NotTested("its state test command needs a local binary")
            return ["-command", f"{c.base}=" + json.dumps(c.statetest)], c.version
        return f

    def revm(work):
        path = full(REVME)
        if not os.access(path, os.X_OK):
            raise NotTested(f"revme={REVME} is not an executable file")
        return ["-command", "revm=" + json.dumps([path, "statetest", "--json-outcome", "--keep-going", "--omit-progress"])], "revme"

    REVME = sim.setting("revme", "")
    out = [("xdc", xdc)] if sim.setting("xdc-src", "") or any(c.base == "xdc" for c in types) else []
    out += [(c.name, own(c)) for c in types if c.has("statetest")]
    return out + ([("revm", revm)] if REVME else [])


def check(suite, name, fn, category, arg):
    if not sim.wanted(suite.name, name):
        return
    test = suite.start_test(name, "", name, category)
    try:
        status, details = "PASS", fn()
    except Exception as e:
        status, details = grade(e)
    suite.end_test(test, status, details + f"\n\nrepeat: python3 neo.py --sim fuzz/statetest {arg} --sim.randomseed {sim.seed}")


def compare(suite, work, name, args, arg):
    """One run of evmdiff. Each finding becomes a test of its own."""
    extra, version = args(work)
    path, geth = worker(work, "geth")
    folder = os.environ.get("NEO_FINDINGS") or "findings"
    p = subprocess.run([os.path.join(work, "evmdiff"), "-worker", f"geth={path}", *extra, "-seed", str(sim.seed), "-first", str(FIRST), "-cases", str(CASES),
                        "-seconds", str(SECONDS), "-forks", FORKS, "-lanes", str(LANES), "-out", os.path.abspath(folder)], capture_output=True, text=True)
    if p.returncode:
        raise Unclear(f"evmdiff stopped with code {p.returncode}: {p.stderr[-1500:]}")
    r = json.loads(p.stdout)
    for f in r["findings"]:
        def fail():
            lines = [f"  {k}: " + ", ".join(f"{n} {x[k] if x[k] != '' else '(not told)'}" for n, x in f["results"].items()) for k in f["fields"]]
            lines += [f"  {n} says: {x['error'][:300]}" for n, x in f["results"].items() if x["error"]]
            raise Fail(f"the EVMs differ in {', '.join(f['fields'])} ({f['fork']})\n" + "\n".join(lines)
                       + f"\nseed {r['seed']}, case {f['case']}. saved as a state test: {f['file']}")
        what = ", ".join(f["kinds"] or ["the transaction"])
        check(suite, f"geth and {name} differ: {what} [{', '.join(f['fields'])}], case {f['case']}", fail, "finding", f"{arg} --set first={f['case']} --set cases=1")
    about = f"{r['cases']} cases ({r['cases'] / max(r['seconds'], .001):.0f} in a second), seed {r['seed']}, cases from {FIRST}, {FORKS}; " \
            f"go-ethereum {geth}, {name} {version}; how they ended: " + ", ".join(f"{k} {n}" for k, n in sorted(r["statuses"].items()))
    if r["findings"]:
        raise Fail(f"{len(r['findings'])} different findings, {r['differ']} cases differ; each finding has a test of its own\n{about}")
    if r["differ"]:
        raise Unclear(f"{r['differ']} cases differed once, but not when they ran again\n{about}")
    if r["statuses"].get("ok", 0) * 10 < r["cases"] or not r["cases"]:
        raise Unclear(f"too few transactions did something\n{about}")
    return about


def main():
    with sim.suite("fuzz-statetest", "Random state tests. A FAIL says that two EVMs differ. It does not say which one is wrong.") as suite, tempfile.TemporaryDirectory() as work:
        types = sim.clients()
        todo = others(types)
        arg = "--client " + ",".join(shlex.quote(c.arg) for c in types)
        arg += "".join(f" --set {shlex.quote(f'{k}={v}')}" for k, v in sim.settings.items() if k not in ("first", "cases", "seconds", "lanes"))
        state = {}

        def ready():
            if not todo:
                raise NotTested("nothing to compare go-ethereum with: add xdc, a client with the role statetest, or --set revme=PATH")
            build(work)
            state["built"] = True
            return ""
        check(suite, "build evmdiff", ready, "launch", arg)
        for name, args in todo if state else ():
            check(suite, f"state tests: geth and {name}", lambda: compare(suite, work, name, args, arg), "programs", arg)


main()
