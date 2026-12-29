"""The feature matrix: every check against every client, from the stored results."""
import argparse, html, json, os, re, sys, time

from . import status
from .inventory import ROOT, ConfigError


def load(logdir):
    """All result files, oldest first. Files from hive work too."""
    out = []
    for name in sorted(os.listdir(logdir)) if os.path.isdir(logdir) else []:
        if not name.endswith(".json") or name == "hive.json":
            continue
        try:
            with open(os.path.join(logdir, name), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("testCases"), dict):
            out.append((name, doc))
    return out


def label(test, client):
    """The check's name without the client's name, so that clients share a row."""
    return test.get("displayName") or test["name"].replace(f" ({client})", "")


def matrix(docs, clients=None, suites=None):
    """The newest result of each check. A check that several clients take part in
    counts for each of them."""
    rows, names, versions = {}, [], {}
    for file, doc in docs:
        if suites and doc["name"] not in suites:
            continue
        for t in doc["testCases"].values():
            who = [i["name"] for i in (t.get("clientInfo") or {}).values()]
            if not who:             # the client did not start, or none was there: the failure must still be seen
                m = re.search(r"\(([^()]+)\)$", t["name"])
                who = [x for x in (m[1].split(", ") if m else ()) if x in (doc.get("clientVersions") or {})] or ["no client"]
            for c in who:
                if clients and c not in clients:
                    continue
                if c not in names:
                    names.append(c)
                versions[c] = (doc.get("clientVersions") or {}).get(c) or versions.get(c, "")
                res = t.get("summaryResult") or {}
                row = rows.setdefault((doc["name"], label(t, c)), {"category": t.get("category", ""), "cells": {}})
                row["cells"][c] = {"status": status.of(res), "details": (res.get("details") or "")[:2000],
                                   "end": t.get("end"), "file": file}
    return {"clients": names, "versions": versions,
            "rows": [{"suite": s, "check": n, **r} for (s, n), r in rows.items()]}


def summary(m):
    """One line for each suite: how many checks each client passed."""
    out = {}
    for r in m["rows"]:
        for c, cell in r["cells"].items():
            out.setdefault(r["suite"], {}).setdefault(c, []).append(cell["status"])
    return {s: {c: status.tally(v) for c, v in per.items()} for s, per in out.items()}


LONG = 200          # a suite with more checks than this is shown in the summary only


def markdown(m):
    esc = lambda x: str(x).replace("|", "\\|")
    totals, size = summary(m), {}
    for r in m["rows"]:
        size[r["suite"]] = size.get(r["suite"], 0) + 1
    lines = ["| Suite | " + " | ".join(map(esc, m["clients"])) + " |", "|---" * (len(m["clients"]) + 1) + "|"]
    for s, per in totals.items():
        cells = [", ".join(f"{n} {k}" for k, n in per.get(c, {}).items()) or "-" for c in m["clients"]]
        lines.append(f"| {esc(s)} | " + " | ".join(cells) + " |")
    lines += ["", "| Suite | Check | " + " | ".join(map(esc, m["clients"])) + " |", "|---" * (len(m["clients"]) + 2) + "|"]
    for r in m["rows"]:
        if size[r["suite"]] > LONG:
            continue
        cells = [r["cells"].get(c, {}).get("status", "-") for c in m["clients"]]
        lines.append(f"| {esc(r['suite'])} | {esc(r['check'])} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def page(m):
    """One file with no outside links, to send to somebody."""
    with open(os.path.join(ROOT, "harness", "assets", "index.html"), encoding="utf-8") as f:
        src = f.read()
    data = json.dumps(m).replace("<", "\\u003c")
    return src.replace("/*DATA*/null", data).replace("{{TITLE}}", "neo matrix " + time.strftime("%Y-%m-%d"))


def main(argv):
    p = argparse.ArgumentParser(prog="neo matrix", description="Write the feature matrix as matrix.html, .md and .json")
    p.add_argument("--logdir", default=os.path.join(ROOT, "workspace", "logs"))
    p.add_argument("--out", default=os.path.join(ROOT, "workspace"))
    p.add_argument("--client", default="", help="only these clients, in this order")
    p.add_argument("--suite", default="", help="only these suites")
    o = p.parse_args(argv)
    pick = [x for x in o.client.split(",") if x]
    m = matrix(load(o.logdir), pick, [x for x in o.suite.split(",") if x])
    if not m["rows"]:
        raise ConfigError(f"no matching results in {o.logdir}")
    m["clients"].sort(key=lambda c: pick.index(c) if pick else 0)
    os.makedirs(o.out, exist_ok=True)
    for ext, text in (("html", page(m)), ("md", markdown(m)), ("json", json.dumps(m, indent=1))):
        with open(os.path.join(o.out, "matrix." + ext), "w", encoding="utf-8") as f:
            f.write(text)
    for c in m["clients"]:
        t = status.tally(r["cells"][c]["status"] for r in m["rows"] if c in r["cells"])
        print(f"{c:22} " + "  ".join(f"{k} {v}" for k, v in t.items()))
    print("wrote " + os.path.join(o.out, "matrix.html"), "(also .md and .json)")
    return 0
