#!/usr/bin/env python3
"""Records simlib/xdpos-v1-chain.rlp.gz, the V1 chain that xdpos/switch starts from.

    NEO_XDC_BIN=/path/to/XDC python3 tools/record_v1.py [last block, default 885]

Four XDC validators make the blocks live, one a second, so this takes about 16 minutes. The
genesis is chains.v1_genesis(). Run it again only when that genesis changes.
"""
import gzip, json, os, shutil, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from harness import genesis, inventory
from harness.drivers import ProcessDriver
from simlib import chains, num, rpc_call
from simlib.targets import validator_env


def main(last):
    xdc = inventory.load_client("xdc")
    xdc.binary = xdc.find_binary()
    base = tempfile.mkdtemp(prefix="neo-record-")
    driver, nodes = ProcessDriver(os.path.join(base, "nodes")), []
    raw = genesis.translate(json.dumps(chains.v1_genesis()).encode(), {})
    try:
        driver.prepare(xdc)
        for i, key in enumerate(chains.validator_keys()):
            nodes.append(driver.start(xdc, validator_env(key, chains.V1_CHAIN), {"/genesis.json": raw}, [],
                                      os.path.join(base, f"{i}.log"), 120))
        urls = [n.execute(["enode.sh"])["stdout"].strip() for n in nodes]
        for n in nodes:
            for u in urls:
                if u != urls[nodes.index(n)]:
                    rpc_call(n.rpc, "admin_addPeer", [u])
        head, moved = 0, time.time()
        while head < last + 3:                  # so that `last` is settled
            time.sleep(5)
            now = num(rpc_call(nodes[0].rpc, "eth_blockNumber", []))
            if now > head:
                head, moved = now, time.time()
                print(f"block {head}", flush=True)
            elif time.time() - moved > 120:
                sys.exit(f"no new block for 120s after {head}. Logs: {base}")
        hashes = {rpc_call(n.rpc, "eth_getBlockByNumber", [hex(last), False])["hash"] for n in nodes}
        if len(hashes) != 1:
            sys.exit(f"the validators disagree on block {last}: {hashes}")
        blocks = [bytes.fromhex(rpc_call(nodes[0].rpc, "debug_getBlockRlp", [i]).removeprefix("0x")) for i in range(1, last + 1)]
    finally:
        driver.cleanup()
    out = os.path.join(ROOT, "simlib", "xdpos-v1-chain.rlp.gz")
    with open(out, "wb") as f:
        f.write(gzip.compress(b"".join(blocks), 9, mtime=0))
    shutil.rmtree(base)
    print(f"{len(blocks)} blocks, {os.path.getsize(out)} bytes, last {hashes.pop()}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 885)
