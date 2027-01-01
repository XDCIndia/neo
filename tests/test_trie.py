"""The proof checker, against a small trie that is built here, and the state-proof check of `differential`."""
import copy, functools, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from simlib import Fail, RPCError, Unclear                                          # noqa: E402
from simlib.eth import keccak, rlp                                                  # noqa: E402
from simlib.trie import EMPTY_CODE, EMPTY_ROOT, BadProof, nibbles, prove            # noqa: E402
from tests.test_differential import load_main                                       # noqa: E402


def packed(path, leaf):
    flag = 2 * leaf + len(path) % 2
    full = [flag] + path if len(path) % 2 else [flag, 0] + path
    return bytes(a << 4 | b for a, b in zip(full[::2], full[1::2]))


@functools.lru_cache(None)
def build(items):
    """Sorted ((path, value), ...) -> the decoded root node."""
    if len(items) == 1:
        return [packed(list(items[0][0]), 1), items[0][1]]
    same = os.path.commonprefix([p for p, _ in items])
    if same:
        return [packed(list(same), 0), link(build(below(items, same)))]
    return [link(build(k)) if k else b"" for k in (below(items, (i,)) for i in range(16))] + [b""]


def below(items, start):
    return tuple((p[len(start):], v) for p, v in items if p[:len(start)] == start)


def link(node):
    return node if len(rlp(node)) < 32 else keccak(rlp(node))


def proof_of(items, key):
    """Root and proof. It follows the way the trie is built and does not use the checker."""
    items = tuple(sorted((tuple(nibbles(keccak(k))), v) for k, v in items.items()))
    if not items:
        return EMPTY_ROOT, []
    out, rest = [], tuple(nibbles(keccak(key)))
    root = keccak(rlp(build(items)))
    while items:
        raw = rlp(build(items))
        if not out or len(raw) >= 32:
            out.append(raw)
        if len(items) == 1:
            break
        step = os.path.commonprefix([p for p, _ in items]) or rest[:1]
        if rest[:len(step)] != step:
            break
        items, rest = below(items, step), rest[len(step):]
    return root, out


class Prove(unittest.TestCase):
    items = {bytes([i, 7]): rlp(b"value %d" % i * 4) for i in range(60)}

    def test_known_root(self):
        self.assertEqual(EMPTY_ROOT.hex(), "56e81f171bcc55a6ff8345e692c0f86e5b48e01b996cadc001622fb5e363b421")
        self.assertEqual(EMPTY_CODE.hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")

    def test_values_and_absence(self):
        for k in list(self.items)[:20]:
            root, proof = proof_of(self.items, k)
            self.assertEqual(prove(root, k, proof), self.items[k])
        for i in range(20):
            root, proof = proof_of(self.items, b"missing %d" % i)
            self.assertIsNone(prove(root, b"missing %d" % i, proof))

    def test_small_nodes_inside_their_parent(self):
        # leaves below 32 bytes only exist deep in a trie, so this one is made by hand
        path = nibbles(keccak(b"k"))
        leaf = [packed(path[62:], 1), b"\x05"]
        branch = [b""] * 17
        branch[path[61]] = leaf
        top = [packed(path[:61], 0), branch]
        self.assertEqual(prove(keccak(rlp(top)), b"k", [rlp(top)]), b"\x05")
        branch[path[61]], branch[path[61] ^ 1] = b"", leaf
        self.assertIsNone(prove(keccak(rlp(top)), b"k", [rlp(top)]))

    def test_every_changed_byte_is_noticed(self):
        k = bytes([3, 7])
        root, proof = proof_of(self.items, k)
        for i, raw in enumerate(proof):
            for at in range(0, len(raw), 7):
                bad = list(proof)
                bad[i] = raw[:at] + bytes([raw[at] ^ 1]) + raw[at + 1:]
                with self.assertRaises(BadProof):
                    prove(root, k, bad)

    def test_short_or_foreign_proof(self):
        root, proof = proof_of(self.items, bytes([3, 7]))
        for bad in ([], proof[:-1], proof[1:]):
            with self.assertRaises(BadProof):
                prove(root, bytes([3, 7]), bad)
        self.assertIsNone(prove(EMPTY_ROOT, b"x", []))


A, C = "0x" + "aa" * 20, "0x" + "22" * 20


class ProofNode:
    """A client with two accounts; the contract C holds slots 0 and 2."""
    name = "fake"

    def __init__(self, change=None, error=None):
        self.change, self.error = change, error
        self.slots = {(0).to_bytes(32, "big"): rlp(7), (2).to_bytes(32, "big"): rlp(2**200)}
        self.storage = proof_of(self.slots, (0).to_bytes(32, "big"))[0]
        self.code = keccak(b"code")
        self.state = {bytes.fromhex(A[2:]): rlp([0, 10**18, EMPTY_ROOT, EMPTY_CODE]),
                      bytes.fromhex(C[2:]): rlp([1, 5, self.storage, self.code])}
        self.root = proof_of(self.state, bytes.fromhex(A[2:]))[0]

    def block(self, n, full=False):
        return {"miner": A, "stateRoot": "0x" + self.root.hex(), "transactions": [{"hash": "0x1", "from": A, "to": C}]}

    def rpc(self, method, who, slots, at):
        if self.error:
            raise RPCError(method, self.error)
        hx = lambda b: "0x" + b.hex()                                               # noqa: E731
        key = bytes.fromhex(who[2:])
        c = who == C
        out = {"address": who, "accountProof": [hx(x) for x in proof_of(self.state, key)[1]],
               "nonce": "0x1" if c else "0x0", "balance": {A: hex(10**18), C: "0x5"}.get(who, "0x0"),
               "storageHash": hx(self.storage if c else EMPTY_ROOT), "codeHash": hx(self.code if c else EMPTY_CODE), "storageProof": []}
        for s in slots:
            k = int(s, 16).to_bytes(32, "big")
            value = {0: "0x7", 2: hex(2**200)}.get(int(s, 16), "0x0") if c else "0x0"
            out["storageProof"].append({"key": s, "value": value, "proof": [hx(x) for x in proof_of(self.slots, k)[1]] if c else []})
        out = copy.deepcopy(out)
        if self.change:
            self.change(who, out)
        return out


class StateProofs(unittest.TestCase):
    def setUp(self):
        self.m = load_main()

    def run_it(self, change=None, error=None):
        n = ProofNode(change, error)
        return self.m.proofs(n, n, [5])

    def test_right_proofs_pass(self):
        self.assertIn("2 accounts and 2 filled slots", self.run_it())

    def test_zero_hashes_for_a_missing_account_pass(self):
        def change(who, r):
            if who == self.m.NOBODY:
                r["codeHash"] = r["storageHash"] = "0x" + "00" * 32
        self.run_it(change)

    def test_lies_fail(self):
        def lie(who, **kw):
            return lambda w, r: r.update(kw) if w == who else None

        def slot(w, r):
            if w == C:
                r["storageProof"][0]["value"] = "0x8"

        def hidden(w, r):
            if w == C:                            # says "empty", but proves a value
                r["storageProof"][2]["value"] = "0x0"
        for change in (lie(A, balance="0x1"), lie(C, nonce="0x0"), lie(C, codeHash="0x" + "00" * 32), lie(A, accountProof=[]),
                       lie(C, storageHash="0x" + EMPTY_ROOT.hex()), lie(self.m.NOBODY, balance="0x1"), lie(C, storageProof=[]), slot, hidden):
            with self.assertRaises(Fail):
                self.run_it(change)

    def test_no_method_and_no_state(self):
        with self.assertRaises(RPCError):
            self.run_it(error={"code": -32601, "message": "the method eth_getProof does not exist"})
        with self.assertRaises(Unclear):
            self.run_it(error={"code": -32000, "message": "missing trie node"})


if __name__ == "__main__":
    unittest.main()
