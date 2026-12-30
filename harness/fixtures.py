"""Official test files by version, in a cache.

    neo fixtures tests@v21.0.3 --only blockchain_tests_engine/for_prague
    neo fixtures rpc                       the RPC tests of ethereum/execution-apis, with the OpenRPC file

Prints the folder. The archive of a release is large, so it is read as a stream: only the wanted
files reach the disk, and they count only after the checksum of the whole archive is right.
"""
import argparse, hashlib, json, os, re, shutil, sys, tarfile, tempfile, urllib.error, urllib.request

from .inventory import ConfigError

CACHE = os.environ.get("NEO_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "neo", "fixtures")
RELEASES = "https://api.github.com/repos/ethereum/execution-specs/releases/tags/"
RPC = "https://codeload.github.com/ethereum/execution-apis/tar.gz/"
OPENRPC = "https://raw.githubusercontent.com/ethereum/execution-apis/assembled-spec/refs-openrpc.json"


class Hashed:
    """A stream that hashes what passes through it."""

    def __init__(self, f):
        self.f, self.sum, self.size = f, hashlib.sha256(), 0

    def read(self, n=-1):
        data = self.f.read(n)
        self.sum.update(data)
        self.size += len(data)
        return data


def fetch(url):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "neo-harness/1.0"}), timeout=60)
    except urllib.error.HTTPError as e:
        raise ConfigError(f"{url}: HTTP {e.code}")
    except OSError as e:
        raise ConfigError(f"{url}: {e}")


def unpack(stream, folder, wanted, digest=""):
    """Write the files for which `wanted(path)` is true. Returns their number."""
    src, count = Hashed(stream), 0
    root = os.path.realpath(folder)
    with tarfile.open(fileobj=src, mode="r|gz") as tar:
        for m in tar:
            path = m.name[2:] if m.name.startswith("./") else m.name
            if not m.isfile() or not wanted(path):
                continue                          # links and devices are never written
            out = os.path.realpath(os.path.join(root, path))
            if not out.startswith(root + os.sep):
                raise ConfigError(f"the archive wants to write outside its folder: {m.name}")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                shutil.copyfileobj(tar.extractfile(m), f)
            count += 1
    while src.read(1 << 20):                      # what is left belongs to the checksum too
        pass
    if digest and src.sum.hexdigest() != digest:
        raise ConfigError(f"checksum is {src.sum.hexdigest()}, the release says {digest}")
    return count


def store(target, fill):
    """Run `fill(folder)` in a new folder, and give it its name only when all went well."""
    if os.path.isdir(target):
        return target
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = tempfile.mkdtemp(dir=os.path.dirname(target), prefix=".part-")
    try:
        fill(tmp)
        os.replace(tmp, target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return target


def release(tag, only=""):
    """The fixtures of one release of ethereum/execution-specs."""
    if not re.fullmatch(r"[\w.@-]+", tag):
        raise ConfigError(f"bad version {tag!r}, expected for example tests@v21.0.3")
    only = only.strip("/")
    name = tag + ("--" + re.sub(r"[^\w.-]+", "-", only) if only else "")

    def fill(folder):
        doc = json.load(fetch(RELEASES + tag))
        assets = [a for a in doc["assets"] if a["name"].endswith(".tar.gz")]
        if len(assets) != 1:
            raise ConfigError(f"{tag} has {len(assets)} archives: {', '.join(a['name'] for a in assets)}")
        a = assets[0]
        digest = (a.get("digest") or "").partition("sha256:")[2]
        if not digest:
            raise ConfigError(f"{tag}: the release gives no checksum")
        print(f"reading {a['name']}, {a['size'] >> 20} MB", file=sys.stderr)
        with fetch(a["browser_download_url"]) as r:
            if not unpack(r, folder, lambda p: p.endswith(".json") and (not only or f"/{only}/" in f"/{p}"), digest):
                raise ConfigError(f"no file in {a['name']} is under {only!r}")
    return store(os.path.join(CACHE, name), fill)


def rpc_tests(ref="main"):
    """tests/ of ethereum/execution-apis and openrpc.json, from one commit where `ref` is one."""
    if not re.fullmatch(r"[\w./-]+", ref) or ".." in ref:
        raise ConfigError(f"bad reference {ref!r}")

    def fill(folder):
        with fetch(RPC + ref) as r:
            unpack(r, folder, lambda p: p.split("/")[1:2] == ["tests"])
        top, = os.listdir(folder)
        for x in os.listdir(os.path.join(folder, top, "tests")):
            os.replace(os.path.join(folder, top, "tests", x), os.path.join(folder, x))
        shutil.rmtree(os.path.join(folder, top))
        with fetch(OPENRPC) as r, open(os.path.join(folder, "openrpc.json"), "wb") as f:
            shutil.copyfileobj(r, f)
    return store(os.path.join(CACHE, "rpc-" + ref.replace("/", "-")), fill)


def main(argv):
    p = argparse.ArgumentParser(prog="neo fixtures", description="Download official test files.")
    p.add_argument("version", help="a release of ethereum/execution-specs, such as tests@v21.0.3, or: rpc, rpc@COMMIT")
    p.add_argument("--only", default="", help="folder inside the archive, such as state_tests/for_prague")
    o = p.parse_args(argv)
    kind, _, ref = o.version.partition("@")
    print(rpc_tests(ref or "main") if kind == "rpc" else release(o.version, o.only))
    return 0
