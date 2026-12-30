"""Random EVM programs for comparing clients, and the code to run, judge and shrink them.

A program is a list of genes. A gene is a small piece of code that leaves the stack `out` items
higher, so genes can be removed one by one and the rest still runs. Everything is plain JSON,
and a case depends on its seed, its number and VERSION only.

One eth_call shows all that a program did: harness() deploys it, runs it with a fixed amount of
gas and returns WORDS. Memory and stack are in the hash of the return data.
"""
import hashlib, random

from .eth import N, address, sign, word

VERSION = 1
M = 2**256
OP = {n: c for start, names in {
    0x00: "STOP ADD MUL SUB DIV SDIV MOD SMOD ADDMOD MULMOD EXP SIGNEXTEND", 0x10: "LT GT SLT SGT EQ ISZERO AND OR XOR NOT BYTE SHL SHR SAR CLZ",
    0x20: "KECCAK256", 0x30: "ADDRESS BALANCE ORIGIN CALLER CALLVALUE CALLDATALOAD CALLDATASIZE CALLDATACOPY CODESIZE CODECOPY GASPRICE "
    "EXTCODESIZE EXTCODECOPY RETURNDATASIZE RETURNDATACOPY EXTCODEHASH", 0x50: "POP MLOAD MSTORE MSTORE8 SLOAD SSTORE JUMP JUMPI PC MSIZE GAS "
    "JUMPDEST TLOAD TSTORE MCOPY PUSH0", 0xA0: "LOG0 LOG1 LOG2 LOG3 LOG4", 0xF0: "CREATE CALL CALLCODE RETURN DELEGATECALL CREATE2",
    0xFA: "STATICCALL", 0xFD: "REVERT INVALID SELFDESTRUCT"}.items() for c, n in enumerate(names.split(), start)}
OP.update({f"DUP{i}": 0x7F + i for i in range(1, 17)}, **{f"SWAP{i}": 0x8F + i for i in range(1, 17)})
FORK_OPS = ("PUSH0", "MCOPY", "TLOAD", "CLZ")       # used only where every client has them
EDGES = sorted({0, 1, 2, 5, 7, 31, 32, 33, 255, 256, 257, M - 1, M - 2} | {2**k + d for k in (31, 32, 63, 64, 127, 128, 255) for d in (-1, 0, 1)})


# ---------------------------------------------------------------- assembler

def push(v):
    b = v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big")
    return bytes([0x5F + len(b)]) + b


def store(data):
    """Code that puts `data` at the start of the memory."""
    return b"".join(b"\x7f" + data[i:i + 32].ljust(32, b"\0") + push(i) + b"\x52" for i in range(0, len(data), 32))


def assemble(genes):
    """Genes to bytes. In `ops`: "ADD", ["PUSH", n], ["DATA", hex], ["RAW", hex], ["LABEL", i], ["REF", i],
    and "CHILD" / "CHILDLEN" for the deployment code of the gene's own program."""
    code, labels, refs = bytearray(), {}, []
    for g, gene in enumerate(genes):
        child = deploy(program(gene["child"])) if gene.get("child") is not None else b""
        for op in gene["ops"]:
            if isinstance(op, str):
                code += store(child) if op == "CHILD" else push(len(child)) if op == "CHILDLEN" else bytes([OP[op]])
                continue
            kind, v = op
            if kind == "LABEL":
                labels[g, v] = len(code)
                code.append(0x5B)
            elif kind == "REF":
                refs.append((len(code) + 1, (g, v)))
                code += b"\x61\0\0"
            else:
                code += push(v) if kind == "PUSH" else store(bytes.fromhex(v)) if kind == "DATA" else bytes.fromhex(v)
    for at, key in refs:
        code[at:at + 2] = labels[key].to_bytes(2, "big")
    return bytes(code)


def program(genes):
    """The genes, then: write the stack behind the memory and return all of it."""
    left = min(16, sum(g["out"] for g in genes))
    return assemble(genes) + b"\x59\x52" * left + b"\x59\x60\0\xf3"


def deploy(code):
    return b"\x61" + len(code).to_bytes(2, "big") + b"\x80\x60\x0c\x60\0\x39\x60\0\xf3" + code


SLOTS = 8
WORDS = ["marker", "deployed", "success", "gas", "return size", "memory and stack"] + [f"storage {i}" for i in range(SLOTS)]
RUN_GAS, CALL_GAS = 3_000_000, 8_000_000
RAW = 0x400


def harness(genes, raw=False):
    """Creation code for eth_call without `to`. With `raw`, 512 bytes of return data follow the words."""
    child = deploy(program(genes))
    put = lambda i: push(32 * i) + b"\x52"

    def build(off):
        c = b"\x61" + len(child).to_bytes(2, "big") + b"\x61" + off.to_bytes(2, "big") + b"\x60\0\x39"      # CODECOPY
        c += b"\x61" + len(child).to_bytes(2, "big") + b"\x60\0\x60\0\xf0"                                  # CREATE
        c += b"\x80\x15\x15" + put(1) + b"\x5a" + b"\x60\0" * 4 + b"\x85" + push(RUN_GAS) + b"\xf4\x5a"     # GAS DELEGATECALL GAS
        c += b"\x90" + put(2) + b"\x90\x03" + put(3) + b"\x3d" + put(4)
        c += b"\x3d\x60\0\x61\x04\0\x3e\x3d\x61\x04\0\x20" + put(5)
        c += b"".join(push(i) + b"\x54" + put(6 + i) for i in range(SLOTS)) + b"\x60\1" + put(0)
        return c + push(RAW + 512 if raw else 32 * len(WORDS)) + b"\x60\0\xf3"
    return build(len(build(0))) + child


# ---------------------------------------------------------------- the right answers

def signed(x):
    return x - M if x >> 255 else x


def _sdiv(a, b):
    a, b = signed(a), signed(b)
    return 0 if not b else (abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)) % M


def _smod(a, b):
    a, b = signed(a), signed(b)
    return 0 if not b else (abs(a) % abs(b) * (-1 if a < 0 else 1)) % M


def _signextend(k, x):
    if k > 30:
        return x
    bits = 8 * k + 8
    x &= (1 << bits) - 1
    return (x - (1 << bits)) % M if x >> (bits - 1) else x


MATH = {      # the first argument is the top of the stack
    "ADD": lambda a, b: (a + b) % M, "MUL": lambda a, b: a * b % M, "SUB": lambda a, b: (a - b) % M,
    "DIV": lambda a, b: a // b if b else 0, "SDIV": _sdiv, "MOD": lambda a, b: a % b if b else 0, "SMOD": _smod,
    "ADDMOD": lambda a, b, n: (a + b) % n if n else 0, "MULMOD": lambda a, b, n: a * b % n if n else 0,
    "EXP": lambda a, b: pow(a, b, M), "SIGNEXTEND": _signextend, "LT": lambda a, b: int(a < b), "GT": lambda a, b: int(a > b),
    "SLT": lambda a, b: int(signed(a) < signed(b)), "SGT": lambda a, b: int(signed(a) > signed(b)), "EQ": lambda a, b: int(a == b),
    "ISZERO": lambda a: int(not a), "AND": lambda a, b: a & b, "OR": lambda a, b: a | b, "XOR": lambda a, b: a ^ b, "NOT": lambda a: a ^ (M - 1),
    "BYTE": lambda i, x: (x >> (8 * (31 - i))) & 255 if i < 32 else 0, "SHL": lambda s, x: (x << s) % M if s < 256 else 0,
    "SHR": lambda s, x: x >> s if s < 256 else 0, "SAR": lambda s, x: (signed(x) >> min(s, 256)) % M, "CLZ": lambda a: 256 - a.bit_length()}

BN = 21888242871839275222246405745257275088696311157297823662689037894645226208583
BN_ORDER = 21888242871839275222246405745257275088548364400416034343698204186575808495617
G2 = "".join("%064x" % x for x in (
    0x198e9393920d483a7260bfb731fb5d25f1aa493335a9e71297e485b7aef312c2, 0x1800deef121f1e76426a00665e5c4479674322d4f75edadd46debd5cd992f6ed,
    0x090689d0585ff075ec9e99ad690c3395bc4b313370b38ef355acdadcd122975b, 0x12c85ea5db8c6deb4aab71808dcb408fe3d1e7690c43d37b4ce6cc0166fa7daa))


def bn_mul(k, p=(1, 2)):
    """k * p on alt_bn128, in Jacobian coordinates: one division at the end instead of one for each step."""
    q = BN
    if not k or not p:
        return None
    x, y = p
    X, Y, Z = 0, 1, 0
    for bit in bin(k)[2:]:
        if Z:                                     # double
            a, b = X * X % q, Y * Y % q
            c = b * b % q
            d, e = 2 * ((X + b) ** 2 - a - c) % q, 3 * a
            X, Y, Z = (e * e - 2 * d) % q, 0, 2 * Y * Z % q
            Y = (e * (d - X) - 8 * c) % q
        if bit == "0":
            continue
        if not Z:                                 # add p
            X, Y, Z = x, y, 1
            continue
        z2 = Z * Z % q
        h, r = (x * z2 - X) % q, (y * z2 * Z - Y) % q
        if not h:
            if r:
                X, Y, Z = 0, 1, 0
                continue
            a, b = x * x % q, y * y % q           # the same point: double p itself
            c = b * b % q
            d, e = 2 * ((x + b) ** 2 - a - c) % q, 3 * a
            X, Z = (e * e - 2 * d) % q, 2 * y % q
            Y = (e * (d - X) - 8 * c) % q
            continue
        h2 = h * h % q
        h3, v = h2 * h % q, X * h2 % q
        X, Z = (r * r - h3 - 2 * v) % q, Z * h % q
        Y = (r * (v - X) - Y * h3) % q
    if not Z:
        return None
    i = pow(Z, -1, q)
    return X * i * i % q, Y * i * i * i % q


def bn_bytes(p):
    return word(p[0]) + word(p[1]) if p else bytes(64)


# ---------------------------------------------------------------- generator

class Gen:
    def __init__(self, seed, number, ops=(), precompiles=None):
        """`ops`: which of FORK_OPS may be used. `precompiles`: address -> known good input."""
        self.r = random.Random(hashlib.sha256(f"{VERSION}:{seed}:{number}".encode()).digest())
        self.ops, self.extra = set(ops), {int(a, 16): bytes.fromhex(i[2:]) for a, i in (precompiles or {}).items()}

    def value(self):
        r = self.r
        return r.choice(EDGES) if r.random() < .75 else r.getrandbits(r.choice((8, 64, 160, 256)))

    def offset(self):
        return self.r.randrange(256) if self.r.random() < .985 else self.r.choice((2**32, 2**63, 2**64, M - 1, 2**20))

    def expression(self, depth=2, root=None):
        """(ops, value) of random arithmetic on constants. `root` is the last operation, if given."""
        r = self.r
        if not root and (not depth or r.random() < .25):
            v = self.value()
            return [["PUSH", v]], v
        name = root or r.choice([n for n in MATH if n not in FORK_OPS or n in self.ops])
        args = [self.expression(depth - 1 if not root or depth > 1 else 0) for _ in range(MATH[name].__code__.co_argcount)]
        if name in ("BYTE", "SHL", "SHR", "SAR", "SIGNEXTEND") and r.random() < .8:
            x = r.getrandbits(256) | 1 << 255 | 1      # a number with many zero bytes hides a wrong index
            args[1] = [["PUSH", x]], x
        return [o for ops, _ in reversed(args) for o in ops] + [name], MATH[name](*(v for _, v in args))

    def math(self, turn=None):
        """With `turn`, every operation gets its turn, mostly on plain constants: random choice
        alone leaves pairs such as BYTE and an index of 2**64 out for a long time."""
        names = [n for n in MATH if n not in FORK_OPS or n in self.ops]
        ops, v = self.expression() if turn is None else self.expression(self.r.choice((1, 1, 1, 2)), names[turn % len(names)])
        if len(ops) == 1:
            ops, v = ops + ["NOT"], v ^ (M - 1)
        return {"kind": "math", "ops": ops, "out": 1, "want": hex(v)}

    def memory(self):
        r, v, o = self.r, lambda: ["PUSH", self.value()], lambda: ["PUSH", self.offset()]
        pick = r.choice(["MSTORE", "MSTORE8", "MLOAD", "KECCAK256", "CALLDATACOPY", "CODECOPY", "CALLDATALOAD"] + ["MCOPY"] * 2 * ("MCOPY" in self.ops))
        if pick in ("MSTORE", "MSTORE8"):
            return {"kind": "memory", "ops": [v(), o(), pick], "out": 0}
        if pick in ("MLOAD", "CALLDATALOAD"):
            return {"kind": "memory", "ops": [o(), pick], "out": 1}
        if pick == "KECCAK256":
            return {"kind": "memory", "ops": [o(), o(), pick], "out": 1}
        return {"kind": "memory", "ops": [v(), o(), "MSTORE"] * (pick == "MCOPY") + [o(), o(), o(), pick], "out": 0}

    def storage(self):
        r = self.r
        slot, v = lambda: ["PUSH", r.randrange(5)], lambda: ["PUSH", r.randrange(3)]
        if "TLOAD" in self.ops and r.random() < .3:
            s = slot()
            return {"kind": "transient", "ops": [v(), s, "TSTORE", s if r.random() < .7 else slot(), "TLOAD"], "out": 1}
        if r.random() < .2:       # one slot through many values: the hard part of the gas and refund rules
            s = slot()
            return {"kind": "storage", "ops": [x for n in r.choice(((1, 2, 0, 3, 0), (1, 0, 1), (2, 2, 1, 0))) for x in (["PUSH", n], s, "SSTORE")], "out": 0}
        return {"kind": "storage", "ops": [v(), slot(), "SSTORE"] if r.random() < .6 else [slot(), "SLOAD"], "out": 0} if r.random() < .6 else \
            {"kind": "storage", "ops": [slot(), "SLOAD"], "out": 1}

    def flow(self):
        r = self.r
        if r.random() < .5:       # a loop of 1 to 16 rounds that adds to a sum
            return {"kind": "flow", "ops": [["PUSH", self.value()], ["PUSH", r.randint(1, 16)], ["LABEL", 0], "SWAP1", ["PUSH", self.value()], r.choice(("ADD", "XOR", "MUL")),
                                            "SWAP1", ["PUSH", 1], "SWAP1", "SUB", "DUP1", ["REF", 0], "JUMPI", "POP"], "out": 1}
        a, b = self.value(), self.value()
        return {"kind": "flow", "ops": [["PUSH", a], ["PUSH", self.value()], ["REF", 0], "JUMPI", ["PUSH", b], "ADD", ["LABEL", 0]], "out": 1}

    def info(self):
        r, who = self.r, ["PUSH", self.r.choice((0, 1, 4, 9, 0xDEAD, 2**160 + 1))]
        ops = r.choice(([who, "EXTCODESIZE"], [who, "EXTCODEHASH"], [who, "EXTCODEHASH", "POP", who, "EXTCODEHASH"], ["ADDRESS", "EXTCODESIZE"], ["CALLDATASIZE"], ["CODESIZE"], ["PC"], ["MSIZE"], ["RETURNDATASIZE"], ["CALLVALUE"])
                       + ((["PUSH0"],) if "PUSH0" in self.ops else ()))
        return {"kind": "info", "ops": ops, "out": 1}

    def gas(self):
        x = self.r.random()
        return 3_000_000 if x < .78 else self.r.randrange(65536) if x < .94 else self.r.randrange(65536, 3_000_000)

    def log(self):
        n = self.r.randrange(5)
        return {"kind": "log", "ops": [["PUSH", self.value()] for _ in range(n)] + [["PUSH", self.offset()], ["PUSH", self.offset()], f"LOG{n}"], "out": 0}

    def precompile(self):
        """A call with an input that mostly gets past the first checks."""
        r = self.r
        a = r.choice([1, 2, 3, 4, 5, 6, 7, 8, 9] + sorted(self.extra))
        want = None
        if a in self.extra:
            data = self.extra[a]
        elif a == 1:
            key, digest = r.randrange(1, N), r.getrandbits(256).to_bytes(32, "big")
            odd, x, y = sign(digest, key)
            if r.random() < .3:
                odd, y = odd ^ 1, N - y         # a high s is valid here
            data, want = digest + word(27 + odd) + word(x) + word(y), "0" * 24 + address(key)[2:]
        elif a in (2, 3, 4):
            data = r.randbytes(r.choice((0, 1, 55, 56, 63, 64, 65, 256))) if hasattr(r, "randbytes") else bytes(r.randrange(256) for _ in range(r.choice((0, 1, 55, 56, 63, 64, 65, 256))))
            want = hashlib.sha256(data).hexdigest() if a == 2 else data.hex() if a == 4 else None
        elif a == 5:
            size = [r.choice((0, 1, 31, 32, 33, 64)) for _ in range(3)]
            b, e, m = (r.choice((0, 1, 2, r.getrandbits(8 * n), 256**n - 1)) % 256**n if n else 0 for n in size)
            data = b"".join(map(word, size)) + b"".join(x.to_bytes(n, "big") for x, n in zip((b, e, m), size))
            want = (pow(b, e, m) if m else 0).to_bytes(size[2], "big").hex() if size[2] else ""
        elif a in (6, 7):
            p, q = (bn_mul(r.choice((0, 1, 2, r.randrange(BN_ORDER)))) for _ in range(2))
            k = r.choice((0, 1, 2, BN_ORDER, BN_ORDER - 1, M - 1, r.getrandbits(256)))
            if a == 7:
                data, want = bn_bytes(p) + word(k), bn_bytes(bn_mul(k % BN_ORDER, p) if p else None).hex()
            else:
                k = r.randrange(BN_ORDER)
                j = r.randrange(1, 99)
                data, want = bn_bytes(bn_mul(k)) + bn_bytes(bn_mul(j)), bn_bytes(bn_mul((k + j) % BN_ORDER)).hex()
        elif a == 8:
            p = bn_mul(1 + r.randrange(99))
            data = r.choice((b"", bn_bytes(p) + bytes.fromhex(G2) + bn_bytes((p[0], BN - p[1])) + bytes.fromhex(G2)))
            want = "%064x" % 1
        else:
            data = r.choice((0, 1, 12, 1000)).to_bytes(4, "big") + bytes(r.randrange(256) for _ in range(208)) + bytes([r.choice((0, 1, 1, 2))])
        x = r.random()
        if x < .5 and data:
            want, b = None, bytearray(data)
            if x < .25:
                b[r.randrange(len(b))] ^= 1 << r.randrange(8)
            else:
                b = r.choice((b[:-1], b + b"\0", b[:len(b) // 2]))
            data = bytes(b)
        at = 0x1000
        call = r.choice(("CALL", "STATICCALL", "DELEGATECALL", "CALLCODE"))
        ops = [["DATA", data.hex()], ["PUSH", 64], ["PUSH", at], ["PUSH", len(data)], ["PUSH", 0]] + ([["PUSH", 0]] if call in ("CALL", "CALLCODE") else []) + \
            [["PUSH", a], ["PUSH", 2_000_000], call, "RETURNDATASIZE", ["PUSH", 0], ["PUSH", at], "RETURNDATACOPY", "RETURNDATASIZE", ["PUSH", at], "KECCAK256"]
        return {"kind": f"precompile {a}", "ops": ops, "out": 2, **({} if want is None else {"returns": want})}

    def calls(self, depth):
        """Create a contract that runs a program of its own, and call it."""
        r = self.r
        two, call = r.random() < .4, r.choice(("CALL", "CALLCODE", "DELEGATECALL", "STATICCALL", "STATICCALL"))
        ops = ["CHILD"] + ([["PUSH", r.randrange(3)]] if two else []) + ["CHILDLEN", ["PUSH", 0], ["PUSH", 0], "CREATE2" if two else "CREATE"]
        out = 0
        for _ in range(r.randint(1, 2)):
            ops += [["PUSH", 32], ["PUSH", 0], ["PUSH", 0], ["PUSH", 0]] + ([["PUSH", 0]] if call in ("CALL", "CALLCODE") else [])
            ops += [f"DUP{(6 if call in ('CALL', 'CALLCODE') else 5) + 2 * out}", ["PUSH", self.gas()], call, "RETURNDATASIZE"]
            out += 1
        return {"kind": "create2" if two else "create", "ops": ops, "out": 1 + 2 * out, "child": self.genes(depth - 1, 8)}

    def corner(self):
        """Places where clients have been wrong before."""
        r = self.r
        n = r.choice((1000, 1020, 1023, 1024, 1025, 1030))
        return r.choice((
            {"kind": "returndata end", "ops": [["PUSH", r.choice((1, 33, M - 1))], ["PUSH", r.choice((0, 1, M - 1))], ["PUSH", 0], "RETURNDATACOPY"], "out": 0},
            {"kind": "jump into push data", "ops": [["REF", 0], ["PUSH", 1], "ADD", "JUMP", ["LABEL", 0], ["RAW", "605b"]], "out": 1},
            {"kind": "stack depth", "ops": [["PUSH", 1]] * n + ["POP"] * n, "out": 0},
            {"kind": "selfdestruct", "ops": ["CHILD", "CHILDLEN", ["PUSH", 0], ["PUSH", 0], "CREATE", ["PUSH", 0], ["PUSH", 0], ["PUSH", 0], ["PUSH", 0], ["PUSH", 0], "DUP6", ["PUSH", 100000], "CALL", "DUP2", "EXTCODESIZE"],
             "out": 3, "child": [{"kind": "selfdestruct", "ops": ["CALLER", "SELFDESTRUCT"], "out": 0}]},
            {"kind": "recursion", "ops": [["PUSH", 0], ["PUSH", 0], ["PUSH", 0], ["PUSH", 0], ["PUSH", 0], "ADDRESS", "GAS", "CALL"], "out": 1},
            {"kind": "bad initcode", "ops": [["DATA", r.choice(("60ef60005360016000f3", "fe", "60006000fd", "61600160006000f3", "6160016000f3"))], ["PUSH", 10], ["PUSH", 0], ["PUSH", 0], "CREATE", "RETURNDATASIZE"], "out": 2}))

    def genes(self, depth=2, most=24):
        r, out = self.r, []
        kinds = [(25, self.math), (12, self.memory), (12, self.storage), (12, self.precompile), (10, lambda: self.calls(depth) if depth > 0 else self.math()),
                 (8, self.flow), (6, self.info), (3, self.log), (7, self.corner)]
        for _ in range(r.randint(2, most)):
            out.append(r.choices([k for _, k in kinds], [w for w, _ in kinds])[0]())
        if r.random() < .15:
            out.append({"kind": "end", "ops": [["PUSH", self.offset()], ["PUSH", 0], r.choice(("REVERT", "RETURN"))], "out": 0})
        elif r.random() < .05:
            out.append({"kind": "end", "ops": [r.choice(("STOP", "INVALID", "POP"))] * 20, "out": 0})
        return out


def kinds(genes):
    return {k for g in genes for k in {g["kind"]} | (kinds(g["child"]) if g.get("child") else set())}


# ---------------------------------------------------------------- shrinking

def shrink(genes, same, budget=400):
    """The smallest program for which same(genes) still holds. `same` must ask for the same
    failure, not for any failure, or the search drifts to another bug."""
    left = [budget]

    def ok(g):
        if left[0] <= 0:
            return False
        left[0] -= 1
        try:
            return same(g)
        except Exception:
            return False

    def fewer(items, wrap):
        size = max(1, len(items) // 2)
        while True:
            i, changed = 0, False
            while i < len(items):
                less = items[:i] + items[i + size:]
                if ok(wrap(less)):
                    items, changed = less, True
                else:
                    i += size
            if size == 1 and not changed:
                return items
            size = max(1, size // 2)

    genes = fewer(genes, lambda x: x)
    for i in range(len(genes)):
        if genes[i].get("child"):
            swap = lambda c, i=i: genes[:i] + [{**genes[i], "child": c}] + genes[i + 1:]
            genes = swap(fewer(genes[i]["child"], swap))
        for j, op in enumerate(genes[i]["ops"]):
            if isinstance(op, list) and op[0] == "PUSH" and op[1] > 1:
                for v in (0, 1, op[1] & 0xFF, op[1] & (2**64 - 1), op[1] & (2**128 - 1)):
                    ops = genes[i]["ops"]
                    # The answer belongs to the old constants, so it cannot stay.
                    g = {k: x for k, x in genes[i].items() if k not in ("want", "returns")}
                    try_ = genes[:i] + [{**g, "ops": ops[:j] + [["PUSH", v]] + ops[j + 1:]}] + genes[i + 1:]
                    if v < op[1] and ok(try_):
                        genes = try_
                        break
    return genes


def text(genes, pad=""):
    out = []
    for g in genes:
        out.append(f"{pad}{g['kind']}: " + " ".join(o if isinstance(o, str) else f"{o[0]} {hex(o[1]) if isinstance(o[1], int) else o[1][:200]}" for o in g["ops"][:60]))
        if g.get("child"):
            out += text(g["child"], pad + "    ").splitlines()
    return "\n".join(out)
