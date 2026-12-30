"""What changed between two sets of results. A run that is always red gets ignored, so this fails
only when something became worse.

    neo compare OLD NEW              two result folders, or two matrix.json files
    neo compare --baseline FILE NEW  the failures that are known
    neo compare --write FILE NEW     write such a file from the failures of NEW

A baseline is a JSON list of {"suite", "check", "client", "status", "reason", "until": "2027-03-01"}.
A known FAIL does not excuse an ERROR, such as a test that ran out of time: "status" can be a list.
Stored grades are never changed: a known failure is still a failure.
"""
import argparse, datetime, json, os

from . import report, status
from .inventory import ConfigError, read_json


def cells(path):
    """(suite, check, client) -> grade."""
    if os.path.isdir(path):
        m = report.matrix(report.load(path))
    else:
        m = read_json(path)
    if not isinstance(m, dict) or not m.get("rows"):
        raise ConfigError(f"{path}: no results")
    return {(r["suite"], r["check"], c): x["status"] for r in m["rows"] for c, x in r["cells"].items()}


def compare(old, new, known=(), today=None):
    """{"new failure", "known", "expired", "fixed", "still failing", "vanished", "less sure"} -> keys."""
    today = today or datetime.date.today().isoformat()
    known = {(k["suite"], k["check"], k["client"]): k for k in known}
    out = {k: [] for k in ("new failure", "expired", "less sure", "vanished", "still failing", "known", "fixed")}
    for key, s in new.items():
        was = old.get(key)
        if s in status.BAD:
            if key in known and s in (known[key].get("status") or status.BAD):
                out["expired" if known[key].get("until", "9999") < today else "known"].append(key)
            else:
                out["still failing" if was in status.BAD else "new failure"].append(key)
        elif was in status.BAD or key in known:
            out["fixed"].append(key)
        elif was == status.PASS and s != status.PASS:
            out["less sure"].append(key)          # a PASS that is now UNCLEAR may hide a failure
    out["vanished"] = [k for k in old if k not in new]
    return {k: sorted(v) for k, v in out.items() if v}


def main(argv):
    p = argparse.ArgumentParser(prog="neo compare", description="Show what became better or worse.")
    p.add_argument("--baseline", default="", help="file with known failures")
    p.add_argument("--write", default="", metavar="FILE", help="write the failures of NEW as a baseline")
    p.add_argument("paths", nargs="+", metavar="OLD NEW", help="result folders or matrix.json files; with --baseline, NEW alone is enough")
    o = p.parse_args(argv)
    if len(o.paths) > 2 or (len(o.paths) == 1 and not (o.baseline or o.write)):
        raise ConfigError("give OLD and NEW, or --baseline FILE and NEW")
    new = cells(o.paths[-1])
    if o.write:
        rows = [{"suite": s, "check": c, "client": n, "status": g, "reason": "", "until": (datetime.date.today() + datetime.timedelta(90)).isoformat()}
                for (s, c, n), g in sorted(new.items()) if g in status.BAD]
        with open(o.write, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1)
        print(f"wrote {len(rows)} known failures to {o.write}. Give each one a reason.")
        return 0
    old = cells(o.paths[0]) if len(o.paths) == 2 else {}
    got = compare(old, new, read_json(o.baseline) if o.baseline else ())
    for name, keys in got.items():
        print(f"{name}: {len(keys)}")
        for s, c, n in keys[:40]:
            was = f"{old[s, c, n]} -> " if (s, c, n) in old else ""
            print(f"  {n}: {s} / {c}  {was}{new.get((s, c, n), 'gone')}")
    if not got:
        print("no change")
    return int(bool(got.get("new failure") or got.get("expired")))
