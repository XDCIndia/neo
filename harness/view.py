"""The result viewer, the counterpart of hiveview."""
import argparse, json, os, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import report, status
from .inventory import ROOT


def summary(name, doc):
    results = [t.get("summaryResult") or {} for t in doc["testCases"].values()]
    ends = [t["end"] for t in doc["testCases"].values() if t.get("end")]
    return {"file": name, "name": doc["name"], "simulator": doc.get("simulator", ""),
            "end": max(ends, default=""), "versions": doc.get("clientVersions") or {},
            "tally": status.tally(map(status.of, results))}


def main(argv):
    p = argparse.ArgumentParser(prog="neo view", description="Browse results. Also opens a hive result directory.")
    p.add_argument("--logdir", default=os.path.join(ROOT, "workspace", "logs"))
    p.add_argument("--addr", default="127.0.0.1:8080")
    p.add_argument("--limit", type=int, default=200, help="newest runs to list")
    o = p.parse_args(argv)
    host, _, port = o.addr.rpartition(":")
    server = make_server(os.path.realpath(o.logdir), host or "127.0.0.1", int(port), o.limit)
    print(f"results of {o.logdir}\nopen http://{host or '127.0.0.1'}:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def make_server(logdir, host, port, limit=200):
    with open(os.path.join(ROOT, "harness", "assets", "index.html"), encoding="utf-8") as f:
        index = f.read().replace("{{TITLE}}", "neo").encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            path, q = unquote(u.path), parse_qs(u.query)
            if path == "/":
                return self.send(200, index, "text/html; charset=utf-8")
            if path == "/api/runs":
                docs = report.load(logdir)[-limit:]
                return self.json([summary(n, d) for n, d in reversed(docs)])
            if path == "/api/matrix":
                return self.json(report.matrix(report.load(logdir)))
            if path.startswith("/results/"):
                full = os.path.realpath(os.path.join(logdir, path[len("/results/"):]))
                if full.startswith(logdir + os.sep) and re.search(r"\.(json|log)$", full) and os.path.isfile(full):
                    with open(full, "rb") as f:
                        begin, end = (int(q[k][0]) if q.get(k, ["-"])[0].isdigit() else None for k in ("begin", "end"))
                        f.seek(begin or 0)
                        kind = "application/json" if full.endswith(".json") else "text/plain; charset=utf-8"
                        return self.send(200, f.read() if end is None else f.read(max(0, end - (begin or 0))), kind)
            self.send(404, b"not found", "text/plain")

        def json(self, obj):
            self.send(200, json.dumps(obj).encode(), "application/json")

        def send(self, code, data, kind):
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.send_header("x-content-type-options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server
