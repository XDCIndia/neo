"""Test plans as data: a tree of tasks that runs against a Network. See docs/playbooks.md.

A task is {"task": NAME, ...its settings, "title", "timeout", "save": VARIABLE}. A setting may be
{"$": "expression"}; expressions know the saved variables, comparisons, arithmetic, and/or/not and
a few functions, and nothing else: they are parsed and never given to eval().
"""
import ast, concurrent.futures, itertools, operator, time

from . import Fail, Outcome, RPCError, Unclear, num
from .targets import cut, mesh
from .xdpos import committed

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Div: operator.truediv, ast.Mod: operator.mod,
       ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
       ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b, ast.USub: operator.neg, ast.Not: operator.not_}
CALLS = {"len": len, "min": min, "max": max, "sum": sum, "num": num, "abs": abs, "set": set}


def value(text, names):
    def go(n):
        if isinstance(n, ast.Expression):
            return go(n.body)
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            if n.id not in names:
                raise ValueError(f"no variable {n.id!r} in {text!r}; there are: {', '.join(sorted(names)) or 'none'}")
            return names[n.id]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [go(x) for x in n.elts]
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](go(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](go(n.left), go(n.right))
        if isinstance(n, ast.BoolOp):
            stop, v = isinstance(n.op, ast.Or), None
            for x in n.values:
                v = go(x)
                if bool(v) == stop:
                    break
            return v
        if isinstance(n, ast.Compare):
            left = go(n.left)
            for op, right in zip(n.ops, n.comparators):
                right = go(right)
                if type(op) not in OPS or not OPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(n, ast.Subscript):
            i = n.slice.value if type(n.slice).__name__ == "Index" else n.slice       # Python 3.8 and older
            return go(n.value)[go(i)]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in CALLS and not n.keywords:
            return CALLS[n.func.id](*map(go, n.args))
        raise ValueError(f"{type(n).__name__} is not allowed in {text!r}")
    return go(ast.parse(text, mode="eval"))


def fill(x, names):
    """Replace every {"$": ...} in a setting."""
    if isinstance(x, dict):
        return value(x["$"], names) if set(x) == {"$"} else {k: fill(v, names) for k, v in x.items()}
    return [fill(v, names) for v in x] if isinstance(x, list) else x


# ---- tasks: fn(world, settings) -> value for "save"

def nodes_of(w, which):
    """`which`: "validators", "all", a number, or a list of numbers."""
    if which in (None, "all"):
        return w.nodes
    if which == "validators":
        return w.nodes[:w.validators]
    return [w.nodes[i] for i in (which if isinstance(which, list) else [which])]


def wait_blocks(w, count=None, block=None, final=False, node="all"):
    read = committed if final else (lambda n: n.head())
    them = nodes_of(w, node)
    goal = block if block is not None else max(map(read, them)) + (count or 1)
    while not all(read(n) >= goal for n in them):
        w.sleep(1)
    return goal


def rpc(w, method, params=(), node=0, error=False):
    n, = nodes_of(w, node)
    try:
        r = n.rpc(method, *params)
    except RPCError as e:
        if error and not e.no_method:
            return e.message
        raise
    if error:
        raise Fail(f"{method} answered and should have failed: {str(r)[:200]}")
    return r


def check(w, that, text=""):
    if not that:
        raise Fail(text or "a check is false")


def partition(w, groups):
    sides = [[w.nodes[i] for i in g] for g in groups]
    for a, b in itertools.combinations(sides, 2):
        cut(a, b)


def each(name):
    def go(w, node):
        for n in nodes_of(w, node):
            getattr(n, name)()
    return go


def same_block(w, block=None, node="all"):
    them = nodes_of(w, node)
    at = min(n.head() for n in them) if block is None else block
    got = {f"{n.name}/{i}": n.block(at)["hash"] for i, n in enumerate(them)}
    if len(set(got.values())) > 1:
        raise Fail(f"different blocks at height {at}: {got}")
    return at


TASKS = {"wait_blocks": wait_blocks, "rpc": rpc, "check": check, "partition": partition, "same_block": same_block,
         "heal": lambda w: mesh(w.nodes), "pause": each("pause"), "resume": each("resume"), "crash": each("crash"), "start": each("start_again"),
         "sleep": lambda w, seconds: w.sleep(seconds), "set": lambda w, value: value}
CONTROL = {"sequence", "concurrent", "matrix", "retry", "expect_failure", "background"}
COMMON = {"task", "title", "timeout", "save"}


def problems(task, at="plan"):
    """Mistakes in a plan, before anything starts."""
    if not isinstance(task, dict) or "task" not in task:
        return [f"{at}: no `task`"]
    name = task["task"]
    if name in CONTROL:
        subs = task.get("tasks") if name in ("sequence", "concurrent", "matrix", "background") else [task.get("run")]
        if not isinstance(subs, list) or not subs:
            return [f"{at}: {name} needs tasks"]
        extra = set(task) - COMMON - {"tasks", "run", "cleanup", "values", "as", "times", "pause", "concurrent"}
        return [f"{at}: unknown setting {x!r}" for x in extra] + [p for i, t in enumerate(subs + task.get("cleanup", [])) for p in problems(t, f"{at}/{name}[{i}]")]
    if name not in TASKS:
        return [f"{at}: no task {name!r}; there are {', '.join(sorted(set(TASKS) | CONTROL))}"]
    code = getattr(TASKS[name], "__code__")
    known = set(code.co_varnames[1:code.co_argcount])
    return [f"{at}: {name} has no setting {x!r}; it has {', '.join(sorted(known)) or 'none'}" for x in set(task) - COMMON - known]


class Late(Outcome):
    status = "FAIL"


class World:
    def __init__(self, nodes, validators, names=None):
        self.nodes, self.validators, self.names = nodes, validators, names if names is not None else {}
        self.log, self.end, self.jobs, self.start = [], float("inf"), [], time.time()

    def scope(self, seconds=None, **names):
        """The same world with an earlier end, and variables of its own on top."""
        w = World.__new__(World)
        w.__dict__.update(self.__dict__)
        w.end = min(self.end, time.time() + seconds) if seconds else self.end
        w.names = {**self.names, **names} if names else self.names
        return w

    def sleep(self, seconds):
        if time.time() + seconds > self.end:
            time.sleep(max(0, self.end - time.time()))
            raise Late("out of time")
        time.sleep(seconds)

    def run(self, task, depth=0):
        name, title = task["task"], task.get("title") or task["task"]
        w, begin = self.scope(task.get("timeout")), time.time()
        line = [f"{begin - self.start:6.1f}s {'  ' * depth}{title}"]
        self.log.append(line)
        try:
            out = getattr(w, "do_" + name)(task, depth) if name in CONTROL else TASKS[name](w, **fill({k: v for k, v in task.items() if k not in COMMON}, w.names))
        except Exception as e:
            line.append(f": {type(e).__name__}: {str(e)[:200]}")
            raise type(e)(f"{title}: {e}") if type(e) in (Fail, Late, Unclear) else e
        line.append(f" ok, {time.time() - begin:.1f}s")
        if "save" in task:
            self.names[task["save"]] = out
        return out

    def do_sequence(self, t, depth):
        try:
            for x in t["tasks"]:
                self.run(x, depth + 1)
        finally:
            free = self.scope()
            free.end = time.time() + 120                # cleanup gets its time even when the plan ran out of it
            for x in t.get("cleanup", []):
                try:
                    free.run(x, depth + 1)
                except Exception:
                    pass                                 # it is in the log; the first error counts

    def do_concurrent(self, t, depth):
        with concurrent.futures.ThreadPoolExecutor(len(t["tasks"])) as pool:
            jobs = [pool.submit(self.run, x, depth + 1) for x in t["tasks"]]
        for j in jobs:
            j.result()

    def do_background(self, t, depth):
        """Goes on while the next tasks run. The plan ends only when it is done, and fails if it failed."""
        pool = concurrent.futures.ThreadPoolExecutor(1)
        self.jobs.append(pool.submit(self.do_sequence, t, depth))
        pool.shutdown(wait=False)

    def do_matrix(self, t, depth):
        for v in fill(t["values"], self.names):
            w = self.scope(**{t.get("as", "item"): v})
            for x in t["tasks"]:
                w.run(x, depth + 1)

    def do_retry(self, t, depth):
        for left in range(t.get("times", 3) - 1, -1, -1):
            try:
                return self.run(t["run"], depth + 1)
            except Exception:
                if not left or time.time() > self.end:
                    raise
                self.sleep(t.get("pause", 2))

    def do_expect_failure(self, t, depth):
        """Only a FAIL counts as the failure that the plan expects, not a broken connection."""
        try:
            self.run(t["run"], depth + 1)
        except Fail as e:
            return str(e)
        except Late as e:
            return str(e)
        raise Fail("this should have failed")

    def play(self, plan):
        try:
            self.run(plan)
        finally:
            for j in self.jobs:
                j.exception(300)
        for j in self.jobs:
            j.result()
        return self.text()

    def text(self):
        return "\n".join("".join(x) for x in self.log)
