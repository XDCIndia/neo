"""Just enough Ethereum for test setup: keccak, RLP, addresses, signed transactions.

Not constant-time. For test keys only.
"""
import hashlib, hmac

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


def _f(a):
    rot = lambda x, n: ((x << n) | (x >> (64 - n))) & M64 if n else x
    for rc in RC:
        c = [a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ rot(c[(x + 1) % 5], 1) for x in range(5)]
        a = [a[i] ^ d[i % 5] for i in range(25)]
        x, y, cur = 1, 0, a[1]
        for t in range(24):
            x, y = y, (2 * x + 3 * y) % 5
            i = x + 5 * y
            cur, a[i] = a[i], rot(cur, (t + 1) * (t + 2) // 2 % 64)
        for y in range(0, 25, 5):
            r = a[y:y + 5]
            for x in range(5):
                a[y + x] = r[x] ^ (~r[(x + 1) % 5] & M64 & r[(x + 2) % 5])
        a[0] ^= rc
    return a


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


def _mul(k, p=G):
    out = None
    while k:
        if k & 1:
            out = _add(out, p)
        p, k = _add(p, p), k >> 1
    return out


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
