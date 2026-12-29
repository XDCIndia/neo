"""A tiny EVM for the tests of the fuzzer. Every step costs 3 gas, which is wrong but the same for all.

`bug` plants one mistake: byte, modexp, mcopy, gas, storage, crash.
"""
import hashlib, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from simlib.eth import keccak, recover, rlp
from simlib.evmgen import BN, BN_ORDER, M, MATH, OP, bn_bytes, bn_mul

NAME = {v: k for k, v in OP.items()}


class Stop(Exception):
    pass


class VM:
    def __init__(self, bug=""):
        self.bug, self.code, self.store, self.temp, self.nonce = bug, {}, {}, {}, {}

    def precompile(self, a, d):
        num = lambda i, n=32: int.from_bytes(d[i:i + n].ljust(n, b"\0"), "big")
        if a == 1:
            v = num(32)
            who = recover(d[:32].ljust(32, b"\0"), d[64:128].ljust(64, b"\0") + bytes([v - 27])) if v in (27, 28) else None
            return bytes(12) + bytes.fromhex(who[2:]) if who else b""
        if a == 2:
            return hashlib.sha256(d).digest()
        if a == 4:
            return d
        if a == 5:
            x, y, z = num(0), num(32), num(64)
            if max(x, y, z) > 1024:
                return None
            body = d[96:].ljust(x + y + z, b"\0")
            b, e, m = (int.from_bytes(p, "big") for p in (body[:x], body[x:x + y], body[x + y:x + y + z]))
            out = pow(b, e, m) if m else 0
            return (out ^ (self.bug == "modexp" and m > 2)).to_bytes(z, "big") if z else b""
        if a in (6, 7):
            pts = [(num(0), num(32))] + ([(num(64), num(96))] if a == 6 else [])
            if any(max(p) >= BN or (p != (0, 0) and (p[1] ** 2 - p[0] ** 3 - 3) % BN) for p in pts):
                return None
            pts = [None if p == (0, 0) else p for p in pts]
            if a == 7:
                return bn_bytes(bn_mul(num(64) % BN_ORDER, pts[0]) if pts[0] else None)
            p, q = pts
            if p and q and p[0] != q[0]:
                m = (q[1] - p[1]) * pow(q[0] - p[0], -1, BN)
                x = (m * m - p[0] - q[0]) % BN
                return bn_bytes((x, (m * (p[0] - x) - p[1]) % BN))
            return bn_bytes(p or q if not (p and q) else bn_mul(2, p) if p == q else None)
        if a == 8:
            return (1).to_bytes(32, "big") if len(d) % 192 == 0 else None
        return keccak(a.to_bytes(20, "big") + d)                  # 3 and 9 only have to be the same for all

    def call(self, me, code, data, gas, static=False, depth=0, caller=0):
        """(ok, return data, gas left). State goes back to what it was if the call fails."""
        saved = {k: dict(v) for k, v in self.store.items()}, {k: dict(v) for k, v in self.temp.items()}, dict(self.code), dict(self.nonce)
        try:
            ok, out, gas = self.run(me, code, data, gas, static, depth, caller)
        except (Stop, IndexError, KeyError, MemoryError, OverflowError):
            ok, out, gas = False, b"", 0
        if not ok:
            self.store, self.temp, self.code, self.nonce = saved
        return ok, out, gas

    def create(self, me, init, gas, salt, depth):
        n = self.nonce.get(me, 1)
        self.nonce[me] = n + 1
        me20 = me.to_bytes(20, "big")
        a = int.from_bytes(keccak(rlp([me20, n]) if salt is None else b"\xff" + me20 + salt.to_bytes(32, "big") + keccak(init))[12:], "big")
        if a in self.code:
            return 0, b"", 0
        ok, out, left = self.call(a, init, b"", gas, False, depth + 1, me)
        if ok and out[:1] != b"\xef" and len(out) <= 24576:
            self.code[a] = out
            return a, b"", left
        return 0, b"" if ok else out, left

    def run(self, me, code, data, gas, static, depth, caller):
        if depth > 12:
            raise Stop
        s, mem, pc, ret, jumps, i = [], bytearray(), 0, b"", set(), 0
        while i < len(code):
            if code[i] == 0x5B:
                jumps.add(i)
            i += code[i] - 0x5E if 0x60 <= code[i] <= 0x7F else 1

        def pop():
            return s.pop()

        def need(o, n):
            if n:
                if o + n > 2**17:
                    raise Stop
                size = (o + n + 31) // 32 * 32
                mem.extend(bytes(max(0, size - len(mem))))

        def read(o, n):
            need(o, n)
            return bytes(mem[o:o + n]) if n else b""

        def write(o, d):
            need(o, len(d))
            if d:
                mem[o:o + len(d)] = d
        part = lambda src, o, n: (bytes(src[o:o + n]) if o < len(src) else b"").ljust(n, b"\0") if n <= 2**17 else (_ for _ in ()).throw(Stop())
        while True:
            op = code[pc] if pc < len(code) else 0
            name = NAME.get(op, "")
            gas -= 3
            if gas < 0:
                raise Stop
            pc += 1
            if 0x60 <= op <= 0x7F:
                n = op - 0x5F
                s.append(int.from_bytes(code[pc:pc + n].ljust(n, b"\0"), "big"))
                pc += n
            elif 0x80 <= op <= 0x8F:
                s.append(s[-(op - 0x7F)] if len(s) >= op - 0x7F else s[len(s)])
            elif 0x90 <= op <= 0x9F:
                k = op - 0x8F
                if len(s) <= k:
                    raise Stop
                s[-1], s[-1 - k] = s[-1 - k], s[-1]
            elif name in MATH:
                a = [pop() for _ in range(MATH[name].__code__.co_argcount)]
                if name == "BYTE" and self.bug == "byte":
                    a[0] %= 2**64
                s.append(MATH[name](*a))
            elif name == "STOP":
                return True, b"", gas
            elif name in ("RETURN", "REVERT"):
                o, n = pop(), pop()
                return name == "RETURN", read(o, n), gas
            elif name == "KECCAK256":
                o, n = pop(), pop()
                s.append(int.from_bytes(keccak(read(o, n)), "big"))
            elif name == "POP":
                pop()
            elif name == "MLOAD":
                s.append(int.from_bytes(read(pop(), 32), "big"))
            elif name in ("MSTORE", "MSTORE8"):
                o, v = pop(), pop()
                write(o, v.to_bytes(32, "big") if name == "MSTORE" else bytes([v & 255]))
            elif name == "MCOPY":
                d, o, n = pop(), pop(), pop()
                x = read(max(d, o), n) and read(o, n)
                if self.bug == "mcopy" and o < d < o + n:
                    for j in range(n):
                        mem[d + j] = mem[o + j]
                else:
                    write(d, x)
            elif name in ("SLOAD", "TLOAD"):
                s.append((self.store if name == "SLOAD" else self.temp).get(me, {}).get(pop(), 0))
            elif name in ("SSTORE", "TSTORE"):
                k, v = pop(), pop()
                if static:
                    raise Stop
                old = self.store.get(me, {}).get(k, 0)
                gas -= 100 if self.bug == "gas" and name == "SSTORE" and old and not v else 0
                if self.bug == "storage" and name == "SSTORE" and k == 3 and old == 2:
                    v = old
                (self.store if name == "SSTORE" else self.temp).setdefault(me, {})[k] = v
            elif name in ("JUMP", "JUMPI"):
                to = pop()
                if name == "JUMP" or pop():
                    if to not in jumps:
                        raise Stop
                    pc = to
            elif name in ("CALLDATACOPY", "CODECOPY", "RETURNDATACOPY"):
                d, o, n = pop(), pop(), pop()
                src = {"CALLDATACOPY": data, "CODECOPY": code, "RETURNDATACOPY": ret}[name]
                if name == "RETURNDATACOPY" and o + n > len(ret):
                    raise Stop
                write(d, part(src, o, n))
            elif name == "CALLDATALOAD":
                s.append(int.from_bytes(part(data, pop(), 32), "big"))
            elif name in ("EXTCODESIZE", "EXTCODEHASH"):
                a = pop() % 2**160
                s.append((len(self.code[a]) if name == "EXTCODESIZE" else int.from_bytes(keccak(self.code[a]), "big")) if a in self.code else 0)
            elif name[:3] == "LOG":
                o, n = pop(), pop()
                [pop() for _ in range(int(name[3]))]
                read(o, n)
                if static:
                    raise Stop
            elif name in ("CREATE", "CREATE2"):
                pop()
                o, n = pop(), pop()
                salt = pop() if name == "CREATE2" else None
                if static:
                    raise Stop
                give = gas - gas // 64
                a, ret, left = self.create(me, read(o, n), give, salt, depth)
                gas += left - give
                s.append(a)
            elif name in ("CALL", "CALLCODE", "DELEGATECALL", "STATICCALL"):
                g, a = pop(), pop() % 2**160
                if name in ("CALL", "CALLCODE"):
                    pop()
                o, n, ro, rn = pop(), pop(), pop(), pop()
                inp = read(o, n)
                need(ro, rn)
                give = min(g, gas - gas // 64)
                if self.bug == "crash" and a == 9 and len(inp) == 214:
                    os._exit(1)
                if 1 <= a <= 9:
                    out = self.precompile(a, inp)
                    ok, ret, left = out is not None, out or b"", give if out is not None else 0
                else:
                    own = me if name in ("DELEGATECALL", "CALLCODE") else a
                    ok, ret, left = self.call(own, self.code.get(a, b""), inp, give, static or name == "STATICCALL", depth + 1, caller if name == "DELEGATECALL" else me)
                gas += left - give
                if rn and ret:
                    mem[ro:ro + min(rn, len(ret))] = ret[:rn]
                s.append(int(ok))
            elif name == "SELFDESTRUCT":
                pop()
                if static:
                    raise Stop
                return True, b"", gas
            elif name == "JUMPDEST":
                pass
            else:
                flat = {"ADDRESS": me, "CALLER": caller, "CALLVALUE": 0, "CALLDATASIZE": len(data), "CODESIZE": len(code), "PC": pc - 1,
                        "RETURNDATASIZE": len(ret), "MSIZE": len(mem), "GAS": gas, "PUSH0": 0}
                if name not in flat:
                    raise Stop
                s.append(flat[name])
            if len(s) > 1024:
                raise Stop


def eth_call(bug=""):
    def run(tx, *_):
        code = bytes.fromhex(tx.get("data", "0x")[2:])
        vm = VM(bug)
        if tx.get("to"):
            out = vm.precompile(int(tx["to"], 16), code)
            return "0x" + (out or b"").hex()
        ok, out, _ = vm.call(0xABCDEF, code, b"", int(tx.get("gas", "0x7a1200"), 16))
        return "0x" + out.hex() if ok else {"code": -32000, "message": "execution reverted"}
    return run
