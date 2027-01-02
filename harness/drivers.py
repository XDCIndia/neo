"""How a client is started.

  endpoint  a node somebody else runs. Nothing is started; only its RPC is used.
  process   a local binary, run by clients/<name>/start.sh. No Docker needed.
  docker    an image built from clients/<name>/Dockerfile, as in hive.

Every driver returns a Node with the same methods, so simulators do not care.
"""
import json, os, platform, shutil, signal, socket, subprocess, threading, time, uuid

from simlib import Outcome, RPCError, TransportError, public_url, rpc_call

from . import inventory


class LaunchError(Exception):
    pass


class Node:
    id = ip = rpc = engine = log = ""
    client = None

    def stop(self): pass
    def pause(self): raise LaunchError(f"{self.client.name}: this driver cannot pause a client")
    def resume(self): raise LaunchError(f"{self.client.name}: this driver cannot resume a client")
    def execute(self, argv): raise LaunchError(f"{self.client.name}: this driver cannot run scripts")
    def kill(self): raise LaunchError(f"{self.client.name}: this driver cannot kill a client")
    def start_again(self, timeout): raise LaunchError(f"{self.client.name}: this driver cannot restart a client")


def free_port(ip="127.0.0.1"):
    with socket.socket() as s:
        s.bind((ip, 0))
        return s.getsockname()[1]


def script_name(argv):
    """Only scripts that ship with the client may be run, never a path."""
    name = argv[0].removeprefix("/hive-bin/") if hasattr(str, "removeprefix") else argv[0].replace("/hive-bin/", "", 1)
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise LaunchError(f"bad script name {argv[0]!r}")
    return name


def wait_port(host, port, timeout, alive):
    end = time.time() + timeout
    while time.time() < end:
        if not alive():
            raise LaunchError("client exited during startup")
        try:
            socket.create_connection((host, port), 1).close()
            return
        except OSError:
            time.sleep(0.15)
    raise LaunchError(f"client did not open port {port} within {timeout:.0f}s")


def tail(path, size=1500):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


# ---------------------------------------------------------------- endpoint

class EndpointDriver:
    def prepare(self, client):
        try:
            client.version = str(rpc_call(client.rpc, "web3_clientVersion", [], timeout=10, tries=2))
        except RPCError:
            client.version = "unknown"            # it answers, but hides its version
        except (TransportError, Outcome) as e:
            raise LaunchError(str(e).replace(client.rpc, public_url(client.rpc)))

    def start(self, client, env, files, networks, log_path, timeout):
        if any(k == "/chain.rlp" or k == "/genesis.json" for k in files):
            raise LaunchError(f"{client.name} is a running node: it cannot take a genesis or a chain")
        n = Node()
        n.id, n.client, n.rpc = uuid.uuid4().hex[:16], client, client.rpc
        return n


# ---------------------------------------------------------------- process

class ProcessNode(Node):
    def __init__(self, client, env, workdir, log_path):
        self.client, self.env, self.workdir, self.log_path = client, env, workdir, log_path
        self.id = uuid.uuid4().hex[:16]

    def alive(self):
        return self.proc.poll() is None

    def _signal(self, sig):
        try:
            os.killpg(self.proc.pid, sig)        # own session, so only our processes
        except ProcessLookupError:
            pass

    def pause(self): self._signal(signal.SIGSTOP)
    def resume(self): self._signal(signal.SIGCONT)

    def kill(self):
        """As in a crash: no time to write anything. The data directory stays."""
        self._signal(signal.SIGKILL)
        self.proc.wait(10)

    def spawn(self):
        with open(self.log_path, "ab") as log:
            self.proc = subprocess.Popen(["bash", os.path.join(self.client.dir, "start.sh")], env=self.env, stdout=log,
                                         stderr=log, stdin=subprocess.DEVNULL, cwd=self.workdir, start_new_session=True)

    def start_again(self, timeout):
        if self.alive():
            raise LaunchError(f"{self.client.name} is still running")
        self.spawn()
        wait_port(self.ip, int(self.rpc.rsplit(":", 1)[1]), timeout, self.alive)

    def stop(self):
        if self.alive():
            self.resume()
            self._signal(signal.SIGTERM)
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self._signal(signal.SIGKILL)
                self.proc.wait(10)
        shutil.rmtree(self.workdir, ignore_errors=True)

    def execute(self, argv):
        script = os.path.join(self.client.dir, "bin", script_name(argv))
        if not os.path.isfile(script):
            raise LaunchError(f"{self.client.name} has no script {argv[0]}")
        p = subprocess.run(["bash", script, *argv[1:]], env=self.env, capture_output=True, text=True, timeout=600)
        return {"exitCode": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


class ProcessDriver:
    """Each node gets its own loopback address on Linux, so every client can use
    the standard port 8545, and hive's own simulators can reach it at http://ip:8545."""

    def __init__(self, base):
        self.base = base          # must be a native disk: xOne puts a Unix socket in its data directory
        self.lock, self.count, self.nodes = threading.Lock(), 0, []
        self.own_ip = platform.system() == "Linux"

    def prepare(self, client):
        if os.name == "nt":
            raise LaunchError("the process driver needs Linux or macOS (use WSL on Windows)")
        if not client.binary:
            raise LaunchError(f"no binary: use --client.bin {client.base}=/path, set "
                              f"{client.spec.get('binary_env', 'binary_env')}, or put "
                              f"`{client.spec.get('binary', '')}` on PATH")
        args = client.spec.get("version_args", ["version"])
        p = subprocess.run([client.binary, *args], capture_output=True, text=True, timeout=30)
        lines = [x.strip() for x in (p.stdout or p.stderr).splitlines() if x.strip()]
        named = [x.split(":", 1)[1].strip() for x in lines if x.lower().startswith("version:")]
        client.version = (named or lines or [""])[0]

    def cleanup(self):
        """Also stops clients that were still starting when the run was interrupted."""
        for n in self.nodes:
            if n.alive():
                n.stop()
        shutil.rmtree(self.base, ignore_errors=True)

    def address(self):
        """A loopback address where nothing listens on 8545 yet."""
        while True:
            with self.lock:
                self.count += 1
                n = self.count + (os.getpid() % 200) * 250
            ip = f"127.{64 + (n >> 16) % 64}.{(n >> 8) % 256}.{n % 254 + 1}"
            with socket.socket() as s:
                try:
                    s.bind((ip, 8545))
                    return ip
                except OSError:
                    continue

    def start(self, client, env, files, networks, log_path, timeout):
        ip = self.address() if self.own_ip else "127.0.0.1"
        ports = (8545, 8546, 8551) if self.own_ip and not client.spec.get("free_ports") else tuple(free_port(ip) for _ in range(3))
        os.makedirs(self.base, 0o700, exist_ok=True)
        workdir = os.path.join(self.base, uuid.uuid4().hex[:12])
        os.makedirs(os.path.join(workdir, "root"))
        root = os.path.join(workdir, "root")
        for name, data in files.items():
            dest = os.path.normpath(os.path.join(root, name.lstrip("/")))
            if not dest.startswith(root + os.sep):
                raise LaunchError(f"bad file name {name!r}")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                f.write(data)
        full = {**os.environ, **client.env, **env, "NEO_ROOT": root,
                "NEO_DATA": os.path.join(workdir, "data"), "NEO_BIN": client.binary,
                "NEO_IP": ip, "NEO_RPC_PORT": str(ports[0]), "NEO_WS_PORT": str(ports[1]),
                "NEO_ENGINE_PORT": str(ports[2]), "NEO_P2P_PORT": str(free_port("0.0.0.0"))}
        n = ProcessNode(client, full, workdir, log_path)
        n.spawn()
        self.nodes.append(n)
        n.ip, n.rpc, n.engine = ip, f"http://{ip}:{ports[0]}", f"http://{ip}:{ports[2]}"
        try:
            live = int(env.get("HIVE_CHECK_LIVE_PORT", "8545"))
            if live:
                wait_port(ip, {8545: ports[0], 8546: ports[1], 8551: ports[2]}.get(live, live), timeout, n.alive)
        except LaunchError as e:
            n.stop()
            raise LaunchError(f"{client.name}: {e}\n--- end of client log ---\n{tail(log_path)}")
        return n


# ---------------------------------------------------------------- docker

def docker(*args, check=True, timeout=120, data=None):
    p = subprocess.run(["docker", *args], capture_output=True, timeout=timeout, input=data)
    if check and p.returncode:
        raise LaunchError(f"docker {args[0]}: {p.stderr.decode('utf-8', 'replace').strip()[-1500:]}")
    return p


class DockerNode(Node):
    def __init__(self, client, cid, logger):
        self.client, self.cid, self.id, self.logger = client, cid, cid[:16], logger

    def alive(self):
        return docker("inspect", "-f", "{{.State.Running}}", self.cid, check=False).stdout.strip() == b"true"

    def pause(self): docker("pause", self.cid)
    def resume(self): docker("unpause", self.cid)
    def kill(self): docker("kill", self.cid)

    def start_again(self, timeout):
        """The same container, so the data is still there. Docker may give it other ports and another address."""
        docker("start", self.cid)
        with open(self.log_path, "ab") as log:
            self.logger = subprocess.Popen(["docker", "logs", "-f", "--since", "0s", self.cid], stdout=log, stderr=log)
        self.find()
        DockerDriver.wait_rpc(self, timeout)

    def find(self):
        out = docker("inspect", "-f", "{{json .NetworkSettings.Networks}}", self.cid).stdout
        self.ip = json.loads(out)["bridge"]["IPAddress"]
        if not self.alive():
            raise LaunchError("client exited during startup")
        host = lambda p: docker("port", self.cid, str(p)).stdout.decode().splitlines()[0].strip()
        self.rpc, self.engine = "http://" + host(8545), "http://" + host(8551)

    def stop(self):
        docker("rm", "-f", "-v", self.cid, check=False)
        if self.logger:
            self.logger.wait(10)

    def execute(self, argv):
        p = docker("exec", self.cid, "/hive-bin/" + script_name(argv), *argv[1:], check=False, timeout=600)
        return {"exitCode": p.returncode, "stdout": p.stdout.decode("utf-8", "replace"),
                "stderr": p.stderr.decode("utf-8", "replace")}


class DockerDriver:
    def __init__(self, run_id, pull=False, nocache=None, output=None):
        self.run_id, self.pull, self.nocache, self.output = run_id, pull, nocache, output
        self.networks = set()

    def build(self, tag, directory, dockerfile="", args=None, context=None):
        cmd = ["docker", "build", "-t", tag, "-f", os.path.join(directory, "Dockerfile" + (f".{dockerfile}" if dockerfile else ""))]
        for k, v in (args or {}).items():
            cmd += ["--build-arg", f"{k}={v}"]
        cmd += ["--pull"] if self.pull else []
        cmd += ["--no-cache"] if self.nocache and self.nocache.search(tag) else []
        p = subprocess.run(cmd + [context or directory], capture_output=not self.output, timeout=7200)
        if p.returncode:
            err = (p.stderr or b"").decode("utf-8", "replace")[-1500:]
            raise LaunchError(f"docker build failed for {tag}\n{err}")

    def prepare(self, client):
        if not shutil.which("docker"):
            raise LaunchError("docker is not installed")
        client.image = "neo/clients/" + client.name.lower() + ":latest"
        args = dict(client.build_args)
        if client.tag:
            args["tag"] = client.tag
        self.build(client.image, client.dir, client.dockerfile, args)
        p = docker("run", "--rm", "--entrypoint", "cat", client.image, "/version.txt", check=False)
        client.version = p.stdout.decode("utf-8", "replace").strip()

    def net(self, name):
        return f"neo-{self.run_id}-{name}"

    def create_network(self, name):
        docker("network", "create", self.net(name))
        self.networks.add(name)

    def remove_network(self, name):
        docker("network", "rm", self.net(name))
        self.networks.discard(name)

    def connect(self, name, node): docker("network", "connect", self.net(name), node.cid)
    def disconnect(self, name, node): docker("network", "disconnect", self.net(name), node.cid)

    def network_ip(self, name, node):
        # hive calls the default docker network "bridge"
        real = name if name == "bridge" else self.net(name)
        out = docker("inspect", "-f", "{{json .NetworkSettings.Networks}}", node.cid).stdout
        nets = json.loads(out)
        if real not in nets:
            raise LaunchError(f"client is not on network {name}")
        return nets[real]["IPAddress"]

    def start(self, client, env, files, networks, log_path, timeout):
        cmd = ["create", "--label", f"neo.run={self.run_id}",
               "-p", "127.0.0.1::8545", "-p", "127.0.0.1::8551"]
        for k, v in {**client.env, **env}.items():
            cmd += ["-e", f"{k}={v}"]
        cid = docker(*cmd, client.image).stdout.decode().strip()
        node = DockerNode(client, cid, None)
        node.log_path = log_path
        try:
            for name, data in files.items():
                self.upload(cid, name, data)
            for name in networks:
                self.connect(name, node)
            docker("start", cid)
            with open(log_path, "ab") as log:
                node.logger = subprocess.Popen(["docker", "logs", "-f", cid], stdout=log, stderr=log)
            node.find()
            live = int(env.get("HIVE_CHECK_LIVE_PORT", "8545"))
            if live in (8545, 8551):
                self.wait_rpc(node, timeout)
            elif live:                               # a beacon node or a validator client
                wait_port(node.ip, live, timeout, node.alive)
        except (LaunchError, subprocess.SubprocessError, IndexError, KeyError, ValueError) as e:
            node.stop()
            raise LaunchError(f"{client.name}: {e}\n--- end of client log ---\n{tail(log_path)}")
        return node

    @staticmethod
    def wait_rpc(node, timeout):
        """docker's port proxy accepts connections before the client listens, so ask
        for an HTTP answer. Any status will do."""
        import http.client, urllib.error, urllib.request
        end = time.time() + timeout
        while time.time() < end:
            if not node.alive():
                raise LaunchError("client exited during startup")
            try:
                urllib.request.urlopen(node.rpc, timeout=2).close()
                return
            except urllib.error.HTTPError:
                return
            except (OSError, http.client.HTTPException):
                time.sleep(0.3)
        raise LaunchError(f"client did not answer on port 8545 within {timeout:.0f}s")

    @staticmethod
    def upload(cid, name, data):
        import io, posixpath, tarfile
        path = posixpath.normpath("/" + name.lstrip("/"))
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            info = tarfile.TarInfo(path.lstrip("/"))
            info.size, info.mode = len(data), 0o644
            t.addfile(info, io.BytesIO(data))
        docker("cp", "-", f"{cid}:/", data=buf.getvalue())

    def cleanup(self):
        for name in list(self.networks):
            docker("network", "rm", self.net(name), check=False)


def choose(client, given, bins):
    """endpoint if it has a URL, a local binary if there is one, else docker.
    A definition of ours without a Dockerfile gives way to the one of hive, if there is a checkout."""
    if client.rpc:
        return "endpoint"
    if given != "docker":
        client.binary = client.find_binary(bins.get(client.name) or bins.get(client.base, ""))
        if client.binary or given == "process":
            return "process"
    has_file = client.dir and os.path.isfile(os.path.join(client.dir, "Dockerfile" + (f".{client.dockerfile}" if client.dockerfile else "")))
    other = not has_file and client.dir and given != "process" and inventory.hive_client(client.base)
    if other:
        client.dir, client.spec = other
        client.roles = client.spec["roles"]
    return "docker" if has_file or other else "process"
