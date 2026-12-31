"""Command line. The run flags have the same names and meaning as hive's."""
import argparse, json, os, re, secrets, signal, subprocess, sys, tempfile, threading, time, types

from . import compare, fixtures, inventory, report, status, view
from .api import Manager, serve
from .drivers import DockerDriver, EndpointDriver, LaunchError, ProcessDriver, choose, tail
from .inventory import ConfigError, ROOT, public_url


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    try:
        if argv[:1] == ["view"]:
            return view.main(argv[1:])
        if argv[:1] == ["compare"]:
            return compare.main(argv[1:])
        if argv[:1] == ["fixtures"]:
            return fixtures.main(argv[1:])
        if argv[:1] == ["matrix"]:
            return report.main(argv[1:])
        if argv[:1] == ["gaps"]:
            return report.gaps_main(argv[1:])
        if argv[:1] == ["list"]:
            p = argparse.ArgumentParser(prog="neo list")
            p.add_argument("--hive", default="")
            inventory.use_hive(p.parse_args(argv[1:]).hive)
            return listing()
        return run(argv)
    except ConfigError as e:
        print(f"neo: {e}", file=sys.stderr)
        return 2


def listing():
    print("Simulators:")
    for s in inventory.simulators():
        print(f"  {s.name:24} {s.description}")
    print("\nClients:")
    for n in inventory.client_names():
        spec = inventory.read_json(os.path.join(ROOT, "clients", n, "client.json"))
        print(f"  {n:24} {spec.get('description', '')}")
    for n in inventory.hive_client_names():
        print(f"  {n:24} defined by hive, Docker only")
    print("\nAny running node:          --client name=http://host:port   (XDC node: name:eth1+xdpos=http://...)")
    return 0


def options(argv):
    p = argparse.ArgumentParser(prog="neo", description="Run simulations against execution clients.",
                                epilog="Other commands: neo list | neo view | neo matrix | neo compare | neo fixtures")
    a = p.add_argument
    a("--sim", help="simulator to run (regular expression on its path)")
    a("--sim.limit", dest="limit", default="", help="only run matching tests: suite/test, both regular expressions")
    a("--sim.parallelism", dest="parallelism", type=int, default=4, help="clients tested at the same time (default 4)")
    a("--hive", default="", metavar="DIR", help="checkout of ethereum/hive: adds its simulators (as hive/...) and its clients")
    a("--hive.clients", dest="hive_clients", action="store_true", help="take a client from the hive checkout even if neo has its own definition")
    a("--sim.buildarg", dest="buildargs", action="append", default=[], metavar="NAME=VALUE", help="build argument for simulator images")
    a("--set", dest="settings", action="append", default=[], metavar="NAME=VALUE", help="setting for the simulator, such as cases=500 (docs/simulators.md)")
    a("--sim.randomseed", dest="seed", type=int, default=0)
    a("--sim.loglevel", dest="loglevel", type=int, default=3, choices=range(6), metavar="0-5")
    a("--sim.timelimit", dest="timelimit", type=float, default=0, help="stop a simulator after this many seconds")
    a("--client", default="", help="comma-separated clients: name, name_tag, or name=http://host:port")
    a("--client.bin", dest="bins", action="append", default=[], metavar="NAME=PATH", help="local binary for a client")
    a("--client.checktimelimit", dest="checktime", type=float, default=180, help="seconds a client may take to start")
    a("--driver", choices=["process", "docker"], help="force how clients are started")
    a("--config", help="JSON run file (docs/commandline.md)")
    a("--reference", default="", help="client name or URL the differential simulators compare against")
    a("--fixtures", default="", help="directory of official test files (see: neo fixtures), for ethereum/statetest and ethereum/blocktest")
    a("--results-root", dest="results", default=os.path.join(ROOT, "workspace", "logs"))
    a("--docker.pull", dest="pull", action="store_true")
    a("--docker.nocache", dest="nocache", default="", metavar="REGEX")
    a("--docker.output", dest="output", action="store_true")
    return p.parse_args(argv)


def run(argv):
    o = options(argv)
    inventory.use_hive(o.hive, o.hive_clients)
    if any("=" not in b for b in o.buildargs + o.settings):
        raise ConfigError("--sim.buildarg and --set need NAME=VALUE")
    clients, sim_cfg, ref = [], {}, o.reference
    if o.config:
        clients, sim_cfg, cfg_ref = inventory.parse_config(o.config)
        ref = ref or cfg_ref
        if o.client:
            want = set(o.client.split(","))
            clients = [c for c in clients if c.name in want or c.base in want]
    elif o.client:
        clients = inventory.parse_clients(o.client)
    if re.match(r"https?://", ref):
        clients.append(inventory.endpoint("reference", ref))
        ref = "reference"
    names = [c.name for c in clients]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ConfigError(f"client listed twice: {', '.join(sorted(dup))}")
    if ref and ref not in names:
        raise ConfigError(f"--reference {ref} is not one of the clients in this run")
    if o.sim:
        sims = inventory.simulators(o.sim)
    else:
        sims = [s for n in sim_cfg for s in inventory.simulators(n) if s.name == n]
    if not sims:
        raise ConfigError(f"no simulator matches {o.sim!r}. See: neo list" if o.sim else "give --sim. See: neo list")
    if not clients:
        raise ConfigError("give --client. See: neo list")
    try:
        nocache = re.compile(o.nocache) if o.nocache else None
        for part in o.limit.split("/", 1):
            re.compile(part)
    except re.error as e:
        raise ConfigError(f"bad regular expression: {e}")
    bins = {}
    for b in o.bins:
        name, sep, path = b.partition("=")
        if not sep:
            raise ConfigError("--client.bin needs NAME=PATH")
        bins[name] = path

    logdir = os.path.abspath(o.results)
    os.makedirs(logdir, exist_ok=True)
    run_id = secrets.token_hex(4)
    docker_driver = DockerDriver(run_id, o.pull, nocache, o.output)
    drivers = {"endpoint": EndpointDriver(), "process": ProcessDriver(os.path.join(tempfile.gettempdir(), f"neo-{run_id}"))}

    ready, broken = [], []
    for c in clients:                       # as in hive, one broken client does not stop the run
        try:
            c.driver = choose(c, o.driver, bins)
            if c.driver == "docker":
                drivers["docker"] = docker_driver
            print(f"client {c.name}: {c.driver}" + (f" {c.binary or public_url(c.rpc)}" if c.driver != "docker" else " (building image)"))
            drivers[c.driver].prepare(c)
            ready.append(c)
        except (LaunchError, ConfigError, subprocess.SubprocessError, OSError) as e:
            broken.append(c.name)
            print(f"client {c.name}: NOT AVAILABLE: {e}", file=sys.stderr)
    if not ready:
        raise ConfigError("no client is available")
    if ref and ref in broken:
        raise ConfigError(f"the reference client {ref} is not available")

    # A plain `kill` must still stop the client processes we started.
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))
    if hasattr(signal, "SIGHUP"):                     # the terminal was closed: stop the clients all the same
        signal.signal(signal.SIGHUP, lambda *a: sys.exit(129))
    statuses, crashed, checks = [], [], 0
    try:
        for s in sims:
            got, ok, n = run_simulator(s, sim_cfg.get(s.name, {}), o, ready, drivers, logdir, ref)
            statuses += got
            checks += n
            crashed += [] if ok else [s.name]
    finally:
        if "docker" in drivers:
            docker_driver.cleanup()
        drivers["process"].cleanup()

    if o.limit and not crashed and not checks:
        print(f"no check matches --sim.limit {o.limit!r}. The part before / is the suite, the part after it the check.", file=sys.stderr)
    print("\n" + ("  ".join(f"{k} {v}" for k, v in status.tally(statuses).items()) or "no tests ran"))
    if broken:
        print(f"not available: {', '.join(broken)}")
    if crashed:
        print(f"simulator failed: {', '.join(crashed)}")
    print(f"results: {logdir}\nview:    python3 neo.py view      matrix: python3 neo.py matrix")
    return int(bool(broken or crashed or not checks or any(s in status.BAD for s in statuses)))


def run_simulator(sim, cfg, o, clients, drivers, logdir, ref):
    log_name = f"{int(time.time())}-simulator-{secrets.token_hex(6)}.log"
    log_path = os.path.join(logdir, log_name)
    print(f"\n=== {sim.name}: {sim.description}")
    out = threading.Lock()

    def show(suite, test):
        r = test.result
        first = r["details"].strip().splitlines()
        with out:
            print(f"  {r['status']:<11} {test.name}" + (f"  {first[0][:110]}" if first and r["status"] != status.PASS else ""))

    limit = f" --sim.limit '{o.limit}'" if o.limit else ""
    manager = Manager(clients, drivers, logdir, sim.name, log_name, o.checktime, show,
                      {"command": f"neo.py --sim {sim.name} --client {','.join(c.name for c in clients)}{limit}"}, o.loglevel)
    in_docker = "run" not in sim.spec
    server = serve(manager, "0.0.0.0" if in_docker else "127.0.0.1")
    port = server.server_address[1]
    env = {"HIVE_SIMULATOR": f"http://127.0.0.1:{port}", "HIVE_TEST_PATTERN": o.limit,
           "HIVE_PARALLELISM": str(max(1, o.parallelism)), "HIVE_LOGLEVEL": str(o.loglevel),
           "NEO_REFERENCE": ref, "NEO_SIM_NAME": sim.name,
           "NEO_SETTINGS": json.dumps(dict(x.split("=", 1) for x in o.settings)),
           "NEO_FINDINGS": os.path.join(logdir, "findings"),
           "NEO_FIXTURES": os.path.abspath(o.fixtures) if o.fixtures else ""}
    if o.seed:
        env["HIVE_RANDOM_SEED"] = str(o.seed)
    ok, why = False, "the simulator ended before this test did"
    proc = None
    try:
        if in_docker:
            tag, d = "neo/simulators/" + sim.name.lower() + ":latest", drivers.setdefault("docker", DockerDriver("sim"))
            ctx_file = os.path.join(sim.dir, "hive_context.txt")
            ctx = os.path.join(sim.dir, open(ctx_file).read().strip()) if os.path.isfile(ctx_file) else sim.dir
            d.build(tag, sim.dir, cfg.get("dockerfile", ""), {**cfg.get("build_args", {}), **dict(b.split("=", 1) for b in o.buildargs)}, ctx)
            env["HIVE_SIMULATOR"] = f"http://host.docker.internal:{port}"
            cmd = ["docker", "run", "--rm", "--name", f"neo-sim-{secrets.token_hex(6)}", "--add-host", "host.docker.internal:host-gateway"]
            manager.sim_node = types.SimpleNamespace(cid=cmd[cmd.index("--name") + 1])
            for k, v in env.items():
                cmd += ["-e", f"{k}={v}"]
            cmd, cwd, full = cmd + [tag], None, None
        else:
            cmd = [sys.executable if x == "python3" else x for x in sim.spec["run"]]
            cwd = sim.dir
            full = {**os.environ, **env, "PYTHONPATH": ROOT, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        with open(log_path, "wb") as log:
            proc = subprocess.Popen(cmd, cwd=cwd, env=full, stdout=log, stderr=subprocess.STDOUT)
            try:
                code = proc.wait(o.timelimit or None)
                ok = code == 0
                why = f"the simulator exited with code {code}"
            except subprocess.TimeoutExpired:
                why = f"the simulator passed the time limit of {o.timelimit:.0f}s"
    except (LaunchError, OSError) as e:
        why = str(e)
    finally:
        if proc and proc.poll() is None:
            if in_docker:                        # ending `docker run` does not end the container
                subprocess.run(["docker", "rm", "-f", cmd[cmd.index("--name") + 1]], capture_output=True)
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        manager.shutdown(why)
        if not ok and not any(s in status.BAD for s in manager.statuses):
            manager.crashed(f"{why}\n--- end of its log ---\n{tail(log_path)}")
        server.shutdown()
        server.server_close()
    if not ok:
        print(f"  simulator {sim.name}: {why}\n  log: {log_path}", file=sys.stderr)
    return manager.statuses, ok, manager.checks
