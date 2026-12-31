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


OURS = ["xdc", "xone", "geth-xdc"]      # the clients we build; the rest are references to learn from
# Features that depend on the beacon chain or blobs: usually not applicable to an XDPoS network.
POS_ONLY = re.compile(r"beacon|blob|kzg|4788|7002|7251|withdrawal|consolidation|deposit", re.I)
HAVE = {"PASS"}                          # a client demonstrably has the feature
# The client ran the check and did not have the feature. A missing result (None / NOT TESTED)
# or "N/A" means we do not know and is never a gap: do not confuse untested with unsupported.
MISS_TESTED = {"UNSUPPORTED", "FAIL", "UNCLEAR", "ERROR"}


def gaps(m, ours=None):
    """For each of our clients, the checks it was tested on, did not pass, and another client did.
    A gap a sibling of ours already passes is marked to copy from the sibling, not pull in."""
    ours = [c for c in (ours or OURS) if c in m["clients"]]
    others = [c for c in m["clients"] if c not in ours]
    out = {c: [] for c in ours}
    for r in m["rows"]:
        if r.get("category") == "launch":
            continue
        cells = r["cells"]
        has = [c for c in m["clients"] if cells.get(c, {}).get("status") in HAVE]
        if not has:                      # nobody passes it: not a gap, just unsupported everywhere
            continue
        sib_have = [c for c in ours if c in has]
        oth_have = [c for c in others if c in has]
        pos = bool(POS_ONLY.search(r["check"]))
        for c in ours:
            st = cells.get(c, {}).get("status")
            if st not in MISS_TESTED:    # only a tested miss is a gap; untested/N/A/pass is not
                continue
            siblings = [s for s in sib_have if s != c]
            if not siblings and not oth_have:
                continue
            if siblings:
                action = f"copy from our {', '.join(siblings)}"
            elif pos:
                action = "likely N/A (beacon/blob) — confirm before skipping"
            else:
                action = f"pull from {', '.join(oth_have[:3])}"
            out[c].append({"suite": r["suite"], "check": r["check"], "status": st,
                           "have": siblings + oth_have, "pos_only": pos, "action": action})
    return {"ours": ours, "versions": m.get("versions", {}), "clients": m["clients"], "by_client": out}


def gaps_markdown(g):
    lines = [f"# NEO feature-gap report — {time.strftime('%Y-%m-%d')}", "",
             "What other clients support that ours do not. `copy from our ...` means a sibling",
             "client of ours already has it; `pull from ...` means only a reference client does.", ""]
    for c in g["ours"]:
        rows = g["by_client"][c]
        ver = g["versions"].get(c, "")
        lines.append(f"## {c} {('— ' + ver) if ver else ''} ({len(rows)} gaps)")
        if not rows:
            lines += ["", "No gaps against the clients in this run.", ""]
            continue
        lines += ["", "| Suite | Check | ours | supported by | action |", "|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['suite']} | {r['check']} | {r['status']} | {', '.join(r['have'])} | {r['action']} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def gaps_main(argv):
    p = argparse.ArgumentParser(prog="neo gaps", description="List, per our client, what other clients support that it does not")
    p.add_argument("--logdir", default=os.path.join(ROOT, "workspace", "logs"))
    p.add_argument("--out", default=os.path.join(ROOT, "workspace"))
    p.add_argument("--ours", default="", help="our clients, comma-separated (default: %s)" % ",".join(OURS))
    p.add_argument("--client", default="", help="only these clients in the comparison")
    p.add_argument("--suite", default="", help="only these suites")
    o = p.parse_args(argv)
    pick = [x for x in o.client.split(",") if x]
    m = matrix(load(o.logdir), pick, [x for x in o.suite.split(",") if x])
    if not m["rows"]:
        raise ConfigError(f"no matching results in {o.logdir}")
    g = gaps(m, [x for x in o.ours.split(",") if x] or None)
    os.makedirs(o.out, exist_ok=True)
    with open(os.path.join(o.out, "gaps.md"), "w", encoding="utf-8") as f:
        f.write(gaps_markdown(g))
    with open(os.path.join(o.out, "gaps.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(g, indent=1))
    for c in g["ours"]:
        print(f"{c:22} {len(g['by_client'][c])} gaps")
    print("wrote " + os.path.join(o.out, "gaps.md"), "(also .json)")
    return 0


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
