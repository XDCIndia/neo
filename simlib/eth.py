"""Just enough Ethereum for test setup: keccak, RLP, addresses, signed transactions.

Not constant-time. For test keys only.
"""
import functools, hashlib, hmac

M64 = (1 << 64) - 1
RC, _r = [], 1
for _ in range(24):
    c = 0
    for j in range(7):
        if _r & 1:
            c |= 1 << ((1 << j) - 1)
        _r = (_r << 1) ^ (0x171 if _r & 0x80 else 0)
    RC.append(c)
del _r


def _unrolled():
    """Source of the permutation with every index worked out: five times faster than loops."""
    out = ["def _f(a):", "    " + ",".join(f"a{i}" for i in range(25)) + " = a", "    for rc in RC:"]
    line = lambda x: out.append("        " + x)
    rot = lambda v, n: f"(({v} << {n}) & M64 | {v} >> {64 - n})" if n else v
    for x in range(5):
        line(f"c{x} = " + " ^ ".join(f"a{x + 5 * y}" for y in range(5)))
    for x in range(5):
        line(f"d{x} = c{(x - 1) % 5} ^ " + rot(f"c{(x + 1) % 5}", 1))
    line("; ".join(f"a{i} ^= d{i % 5}" for i in range(25)))
    x, y, at = 1, 0, 1
    line("b0 = a0")
    for t in range(24):
        x, y = y, (2 * x + 3 * y) % 5
        line(f"b{x + 5 * y} = " + rot(f"a{at}", (t + 1) * (t + 2) // 2 % 64))
        at = x + 5 * y
    for i in range(25):
        x, y = i % 5, i - i % 5
        line(f"a{i} = b{i} ^ (~b{y + (x + 1) % 5} & b{y + (x + 2) % 5})" + (" ^ rc" if not i else ""))
    return "\n".join(out + ["    return [" + ",".join(f"a{i}" for i in range(25)) + "]"])


exec(_unrolled())         # defines _f


def keccak(data):
    rate, a = 136, [0] * 25
    pad = rate - len(data) % rate
    data = bytes(data) + (b"\x81" if pad == 1 else b"\x01" + b"\0" * (pad - 2) + b"\x80")
    for off in range(0, len(data), rate):
        for i in range(rate // 8):
            a[i] ^= int.from_bytes(data[off + 8 * i:off + 8 * i + 8], "little")
        a = _f(a)
    return b"".join(x.to_bytes(8, "little") for x in a[:4])


def rlp(x):
    if isinstance(x, int):
        x = x.to_bytes((x.bit_length() + 7) // 8, "big")
    if isinstance(x, (bytes, bytearray)):
        if len(x) == 1 and x[0] < 0x80:
            return bytes(x)
        body, base = bytes(x), 0x80
    else:
        body, base = b"".join(map(rlp, x)), 0xC0
    if len(body) < 56:
        return bytes([base + len(body)]) + body
    n = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([base + 55 + len(n)]) + n + body


P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _add(p, q):
    if p is None or q is None:
        return p or q
    if p[0] == q[0]:
        if (p[1] + q[1]) % P == 0:
            return None
        m = 3 * p[0] * p[0] * pow(2 * p[1], -1, P)
    else:
        m = (q[1] - p[1]) * pow(q[0] - p[0], -1, P)
    x = (m * m - p[0] - q[0]) % P
    return x, (m * (p[0] - x) - p[1]) % P


def _jadd(p, q):
    """Jacobian p plus affine q. No inversion, which is the slow part."""
    if p is None:
        return q[0], q[1], 1
    x, y, z = p
    zz = z * z % P
    h, r = (q[0] * zz - x) % P, (q[1] * zz * z - y) % P
    if not h:
        return _jdouble(p) if not r else None
    hh = h * h % P
    hhh, v = h * hh % P, x * hh % P
    nx = (r * r - hhh - 2 * v) % P
    return nx, (r * (v - nx) - y * hhh) % P, z * h % P


def _jdouble(p):
    if p is None:
        return None
    x, y, z = p
    yy = y * y % P
    s, m = 4 * x * yy % P, 3 * x * x % P
    nx = (m * m - 2 * s) % P
    return nx, (m * (s - nx) - 8 * yy * yy) % P, 2 * y * z % P


def _affine(p):
    if p is None:
        return None
    i = pow(p[2], -1, P)
    return p[0] * i * i % P, p[1] * i * i * i % P


@functools.lru_cache(None)
def _table():
    """i * 16**w * G for every digit i and place w, made once: signing then needs 64 additions."""
    out, base = [], G
    for _ in range(64):
        row = [None, base]
        for _ in range(14):
            row.append(_add(row[-1], base))
        out.append(row)
        base = _add(row[-1], base)
    return out


def _mul(k, p=G):
    out = None
    if p == G:
        for row in _table():
            if k & 15:
                out = _jadd(out, row[k & 15])
            k >>= 4
        return _affine(out)
    for bit in bin(k)[2:] if k else "":
        out = _jdouble(out)
        if bit == "1":
            out = _jadd(out, p)
    return _affine(out)


def address(key):
    x, y = _mul(key)
    return "0x" + keccak(x.to_bytes(32, "big") + y.to_bytes(32, "big"))[12:].hex()


def test_key(name):
    """A key anybody can derive from its name. Never send value to it."""
    return int.from_bytes(hashlib.sha256(b"neo test key " + name.encode()).digest(), "big") % N


def sign(digest, key):
    """(recovery id, r, s), low s, RFC 6979 nonce."""
    d, k, v = key.to_bytes(32, "big"), b"\0" * 32, b"\1" * 32
    mac = lambda k, m: hmac.new(k, m, hashlib.sha256).digest()
    h = (int.from_bytes(digest, "big") % N).to_bytes(32, "big")
    for tag in (b"\0", b"\1"):
        k = mac(k, v + tag + d + h)
        v = mac(k, v)
    while True:
        v = mac(k, v)
        n = int.from_bytes(v, "big")
        if 0 < n < N:
            x, y = _mul(n)
            r, s = x % N, pow(n, -1, N) * (int.from_bytes(h, "big") + x * key) % N
            if r and s and x < N:
                odd = y & 1
                return (odd ^ 1, r, N - s) if s > N // 2 else (odd, r, s)
        k = mac(k, v + b"\0")
        v = mac(k, v)


def legacy_tx(key, chain_id, nonce, to, value=0, gas=21000, gas_price=10**10, data=b""):
    """(raw transaction, hash), both 0x-hex. EIP-155."""
    body = [nonce, gas_price, gas, bytes.fromhex(to[2:]) if to else b"", value, data]
    odd, r, s = sign(keccak(rlp(body + [chain_id, 0, 0])), key)
    raw = rlp(body + [chain_id * 2 + 35 + odd, r, s])
    return "0x" + raw.hex(), "0x" + keccak(raw).hex()


def typed_tx(key, chain_id, nonce, to, value=0, gas=21000, fee_cap=10**10, tip=None, data=b"", access=(), auths=None):
    """(raw transaction, hash). EIP-7702 if there are `auths`, EIP-1559 if there is a `tip`, else
    EIP-2930. `access` is a list of (address, [slot, ...]); `auths` come from authorization()."""
    kind = 4 if auths is not None else 1 if tip is None else 2
    fees = [fee_cap] if kind == 1 else [tip or 0, fee_cap]
    body = [chain_id, nonce, *fees, gas, bytes.fromhex(to[2:]) if to else b"", value, data,
            [[bytes.fromhex(a[2:]), [word(s) for s in slots]] for a, slots in access]]
    body += [auths] if kind == 4 else []
    odd, r, s = sign(keccak(bytes([kind]) + rlp(body)), key)
    raw = bytes([kind]) + rlp(body + [odd, r, s])
    return "0x" + raw.hex(), "0x" + keccak(raw).hex()


def authorization(key, chain_id, target, nonce):
    """The key's account agrees to run the code of `target` (EIP-7702)."""
    body = [chain_id, bytes.fromhex(target[2:]), nonce]
    return body + list(sign(keccak(b"\5" + rlp(body)), key))


def word(x):
    return x.to_bytes(32, "big")


def unrlp(data):
    """Decode one RLP item: bytes, or a list."""
    def item(i):
        b = data[i]
        if b < 0x80:
            return data[i:i + 1], i + 1
        is_list, base = b >= 0xC0, 0xC0 if b >= 0xC0 else 0x80
        n, i = b - base, i + 1
        if n > 55:
            size = n - 55
            n, i = int.from_bytes(data[i:i + size], "big"), i + size
        end = i + n
        if end > len(data):
            raise ValueError("RLP item runs past the end")
        if not is_list:
            return data[i:end], end
        out = []
        while i < end:
            x, i = item(i)
            out.append(x)
        return out, end
    out, end = item(0)
    if end != len(data):
        raise ValueError("bytes after the RLP item")
    return out


def recover(digest, sig):
    """Address that made this 65-byte r || s || v signature, or None."""
    r, s, odd = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:64], "big"), sig[64] % 27
    if len(sig) != 65 or not 0 < r < N or not 0 < s < N or odd > 1:
        return None
    y = pow(r**3 + 7, (P + 1) // 4, P)
    if y * y % P != (r**3 + 7) % P:
        return None
    y = y if y & 1 == odd else P - y
    inv, z = pow(r, -1, N), int.from_bytes(digest, "big")
    q = _add(_mul(s * inv % N, (r, y)), _mul(-z * inv % N))
    return "0x" + keccak(word(q[0]) + word(q[1]))[12:].hex() if q else None
