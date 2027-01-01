"""Writes seeds.json: signed EIP-7702 authorizations and precompile inputs that get past the first checks.
The Go tool uses only its standard library, so what needs a curve is made here, once. Run: python3 tools/evmdiff/seeds.py"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from simlib.eth import address, keccak, rlp, sign              # noqa: E402
from simlib.evmgen import Gen                                  # noqa: E402

KEYS = {"sender": 0x45a915e4d060149eb4365960e6a7a45f334393093061116b197e3240065ff2d8,     # the usual key of state tests
        "a": int.from_bytes(keccak(b"neo evmdiff a"), "big"), "b": int.from_bytes(keccak(b"neo evmdiff b"), "big")}
CONTRACTS = ["0x" + "%040x" % (0xC0DE0000 + i) for i in range(4)]
TARGETS = CONTRACTS[:3] + ["0x" + "00" * 20, "0x" + "%040x" % 2] + [address(k) for k in KEYS.values()]


def main():
    auths = []
    for who, key in KEYS.items():
        for target in TARGETS:
            for chain, nonce in ((1, 0), (0, 0), (1, 1), (1, 2), (5, 0), (1, 2**64 - 1)):
                odd, r, s = sign(keccak(b"\x05" + rlp([chain, bytes.fromhex(target[2:]), nonce])), key)
                auths.append({"chainId": hex(chain), "address": target, "nonce": hex(nonce), "v": hex(odd), "r": hex(r), "s": hex(s), "signer": address(key)})
    with open(os.path.join(ROOT, "simulators", "features", "evm", "probes.json"), encoding="utf-8") as f:
        probes = [(int(p["address"], 16), p["input"][2:]) for p in json.load(f)["precompiles"]]
    inputs = {}
    for a, data in probes:
        if a != 0x0A:                                          # KZG belongs to blobs, which XDC does not have
            inputs.setdefault(a, set()).add(data)
    for i in range(700):
        gene = Gen("seeds", i).precompile()
        a = int(gene["kind"].split()[1])
        if a in (1, 5, 6, 7, 8, 9) and len(inputs[a]) < 24 and len(gene["ops"][0][1]) < 1200:
            inputs[a].add(gene["ops"][0][1])
    out = {"sender": address(KEYS["sender"]), "key": "0x%064x" % KEYS["sender"], "signers": [address(k) for k in KEYS.values()], "contracts": CONTRACTS,
           "auths": auths, "precompiles": {str(a): sorted(v) for a, v in sorted(inputs.items())}}
    with open(os.path.join(HERE, "seeds.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=0)
        f.write("\n")
    print(len(auths), {a: len(v) for a, v in inputs.items()})


main()
