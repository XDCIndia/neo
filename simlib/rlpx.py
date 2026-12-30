"""A peer in pure Python: the RLPx handshake and frames, Snappy, and the devp2p Hello.

It exists to say things that no honest client says. Slow and not constant-time: for tests only.
Specification: https://github.com/ethereum/devp2p/blob/master/rlpx.md
"""
import hashlib, hmac, os, socket, struct, time

from . import eth
from .eth import _f, _mul, keccak, rlp, unrlp

HELLO, DISCONNECT, PING, PONG, BASE = 0, 1, 2, 3, 16
REASONS = {0: "requested", 1: "network error", 2: "breach of protocol", 3: "useless peer", 4: "too many peers", 5: "already connected",
           6: "incompatible p2p version", 7: "null node identity", 8: "client quitting", 9: "unexpected identity", 10: "connected to self",
           11: "read timeout", 16: "subprotocol error"}


# ------------------------------------------------------------------ AES, encryption only

def _tables():
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i] = exp[i + 255] = x
        log[x] = i
        x ^= x << 1 ^ (0x11B if x & 0x80 else 0)
    box = []
    for a in range(256):
        b = exp[255 - log[a]] if a else 0
        s = b
        for i in range(1, 5):
            s ^= (b << i | b >> 8 - i) & 255
        box.append(s ^ 0x63)
    double = lambda a: a << 1 ^ (0x11B if a & 0x80 else 0)
    t0 = [double(s) << 24 | s << 16 | s << 8 | double(s) ^ s for s in box]
    turn = lambda w, n: (w >> n | w << 32 - n) & 0xFFFFFFFF
    return box, [t0] + [[turn(w, n) for w in t0] for n in (8, 16, 24)]


BOX, T = _tables()


class AES:
    def __init__(self, key):
        n = len(key) // 4
        w, rc = list(struct.unpack(f">{n}I", key)), 1
        sub = lambda v: BOX[v >> 24] << 24 | BOX[v >> 16 & 255] << 16 | BOX[v >> 8 & 255] << 8 | BOX[v & 255]
        for i in range(n, 4 * (n + 7)):
            t = w[-1]
            if i % n == 0:
                t = sub((t << 8 | t >> 24) & 0xFFFFFFFF) ^ rc << 24
                rc = rc << 1 ^ (0x11B if rc & 0x80 else 0)
            elif n > 6 and i % n == 4:
                t = sub(t)
            w.append(w[i - n] ^ t)
        self.keys = [w[i:i + 4] for i in range(0, len(w), 4)]

    def block(self, data):
        t0, t1, t2, t3 = T
        s = [a ^ k for a, k in zip(struct.unpack(">4I", data), self.keys[0])]
        for rk in self.keys[1:-1]:
            s = [t0[s[i] >> 24] ^ t1[s[(i + 1) % 4] >> 16 & 255] ^ t2[s[(i + 2) % 4] >> 8 & 255] ^ t3[s[(i + 3) % 4] & 255] ^ rk[i] for i in range(4)]
        return struct.pack(">4I", *((BOX[s[i] >> 24] << 24 | BOX[s[(i + 1) % 4] >> 16 & 255] << 16 | BOX[s[(i + 2) % 4] >> 8 & 255] << 8
                                     | BOX[s[(i + 3) % 4] & 255]) ^ self.keys[-1][i] for i in range(4)))


class CTR:
    """One key stream that goes on from call to call."""

    def __init__(self, key, iv=bytes(16)):
        self.aes, self.count, self.left = AES(key), int.from_bytes(iv, "big"), b""

    def __call__(self, data):
        while len(self.left) < len(data):
            self.left += self.aes.block(self.count.to_bytes(16, "big"))
            self.count = (self.count + 1) % (1 << 128)
        key, self.left = self.left[:len(data)], self.left[len(data):]
        return xor(data, key)


def xor(a, b):
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


class Hash:
    """Keccak-256 that can be read in the middle."""

    def __init__(self, data=b""):
        self.state, self.rest = [0] * 25, b""
        self.update(data)

    def update(self, data):
        self.rest += data
        while len(self.rest) >= 136:
            self.state, self.rest = self._mix(self.state, self.rest[:136]), self.rest[136:]

    @staticmethod
    def _mix(state, block):
        return _f([a ^ b for a, b in zip(state, struct.unpack("<17Q", block) + (0,) * 8)])

    def digest(self):
        pad = 136 - len(self.rest)
        end = self.rest + (b"\x81" if pad == 1 else b"\x01" + bytes(pad - 2) + b"\x80")
        return struct.pack("<4Q", *self._mix(self.state, end)[:4])


# ------------------------------------------------------------------ Snappy

def varint(n):
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])


def compress(data):
    """Valid Snappy without any compression."""
    out = varint(len(data))
    for i in range(0, len(data), 65536):
        part = data[i:i + 65536]
        out += bytes([61 << 2]) + struct.pack("<H", len(part) - 1) + part
    return out


def decompress(data):
    size = shift = i = 0
    while True:
        size |= (data[i] & 127) << shift
        shift, i = shift + 7, i + 1
        if data[i - 1] < 128:
            break
    out = bytearray()
    while i < len(data):
        tag, i = data[i], i + 1
        if not tag & 3:
            n = tag >> 2
            if n > 59:
                extra = n - 59
                n, i = int.from_bytes(data[i:i + extra], "little"), i + extra
            out += data[i:i + n + 1]
            i += n + 1
            continue
        extra = (0, 1, 2, 4)[tag & 3]
        off, i = int.from_bytes(data[i:i + extra], "little"), i + extra
        n = (tag >> 2) + 1
        if tag & 3 == 1:
            off, n = off | tag >> 5 << 8, (tag >> 2 & 7) + 4
        if not 0 < off <= len(out):
            raise ValueError("bad Snappy copy")
        for _ in range(n):
            out.append(out[-off])
    if len(out) != size:
        raise ValueError("Snappy: another length than announced")
    return bytes(out)


# ------------------------------------------------------------------ the encrypted handshake

def raw(point):
    return point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")


def point(data):
    p = int.from_bytes(data[:32], "big"), int.from_bytes(data[32:64], "big")
    if (p[1] ** 2 - p[0] ** 3 - 7) % eth.P:
        raise ValueError("the public key is not on the curve")
    return p


def shared(key, public):
    return _mul(key, public)[0].to_bytes(32, "big")


def new_key():
    return int.from_bytes(os.urandom(32), "big") % (eth.N - 1) + 1


def _keys(secret):
    k = hashlib.sha256(b"\0\0\0\1" + secret).digest()
    return k[:16], hashlib.sha256(k[16:]).digest()


def seal(public, data):
    """ECIES in the EIP-8 form: with the size in front."""
    eph, iv, size = new_key(), os.urandom(16), struct.pack(">H", len(data) + 113)
    enc, mac = _keys(shared(eph, public))
    body = iv + CTR(enc, iv)(data)
    return size + b"\4" + raw(_mul(eph)) + body + hmac.new(mac, body + size, hashlib.sha256).digest()


def unseal(key, packet):
    size, body, tag = packet[:2], packet[67:-32], packet[-32:]
    enc, mac = _keys(shared(key, point(packet[3:67])))
    if hmac.new(mac, body + size, hashlib.sha256).digest() != tag:
        raise ValueError("wrong MAC in the handshake")
    return CTR(enc, body[:16])(body[16:])


def first_item(data):
    """The RLP list at the start: EIP-8 allows padding after it."""
    b = data[0]
    n = b - 0xC0 + 1 if b < 0xF8 else int.from_bytes(data[1:b - 0xF6], "big") + b - 0xF6
    return unrlp(data[:n])


class Closed(Exception):
    """The other side ended the connection. `reason` is its Disconnect code, or None."""

    def __init__(self, text, reason=None):
        super().__init__(text)
        self.reason = reason


class Peer:
    """One connection. `Peer.dial(enode)` gives a peer that has done the handshake and exchanged Hello."""

    def __init__(self, sock, key=None):
        self.sock, self.key, self.snappy, self.hello = sock, key or new_key(), False, None

    @classmethod
    def dial(cls, enode, caps=(), key=None, timeout=10, hello=True):
        public, _, where = enode.split("//")[1].partition("@")
        host, _, port = where.split("?")[0].rpartition(":")
        try:
            sock = socket.create_connection((host.strip("[]"), int(port)), timeout)
        except OSError as e:
            raise Closed(f"no connection to {host}:{port}: {e}")
        p = cls(sock, key)
        try:
            p.start(point(bytes.fromhex(public)))
            if hello:
                p.greet(caps)
        except BaseException:
            p.close()
            raise
        return p

    def __enter__(self): return self
    def __exit__(self, *a): self.close()
    def close(self): self.sock.close()

    def _read(self, n):
        out = b""
        while len(out) < n:
            try:
                part = self.sock.recv(n - len(out))
            except socket.timeout:
                raise TimeoutError("no answer") from None
            except OSError as e:
                raise Closed(f"connection lost: {e}")
            if not part:
                raise Closed("the other side closed the connection")
            out += part
        return out

    def _write(self, data):
        try:
            self.sock.sendall(data)
        except OSError as e:
            raise Closed(f"connection lost: {e}")

    def start(self, public):
        nonce, eph = os.urandom(32), new_key()
        odd, r, s = eth.sign(xor(shared(self.key, public), nonce), eph)
        sig = r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([odd])
        auth = seal(public, rlp([sig, raw(_mul(self.key)), nonce, 4]) + bytes(100))
        self._write(auth)
        size = self._read(2)
        ack = size + self._read(int.from_bytes(size, "big"))
        theirs, their_nonce = first_item(unseal(self.key, ack))[:2]
        self._secrets(shared(eph, point(theirs)), their_nonce, nonce, auth, ack, True)

    def answer(self):
        """The other half of start(), so that the tests can talk to themselves."""
        size = self._read(2)
        auth = size + self._read(int.from_bytes(size, "big"))
        sig, public, nonce = first_item(unseal(self.key, auth))[:3]
        digest = xor(shared(self.key, point(public)), nonce)
        eph_address = eth.recover(digest, sig)
        r, s, odd = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:64], "big"), sig[64]
        y = pow(r ** 3 + 7, (eth.P + 1) // 4, eth.P)
        y, inv = y if y & 1 == odd else eth.P - y, pow(r, -1, eth.N)
        theirs = eth._add(_mul(s * inv % eth.N, (r, y)), _mul(-int.from_bytes(digest, "big") * inv % eth.N))
        if "0x" + keccak(raw(theirs))[12:].hex() != eph_address:
            raise ValueError("bad signature in the handshake")
        mine, eph = os.urandom(32), new_key()
        ack = seal(point(public), rlp([raw(_mul(eph)), mine, 4]) + bytes(100))
        self._write(ack)
        self._secrets(shared(eph, theirs), mine, nonce, ack, auth, False)

    def _secrets(self, ephemeral, answer_nonce, first_nonce, sent, got, first):
        key = keccak(ephemeral + keccak(ephemeral + keccak(answer_nonce + first_nonce)))
        mac = keccak(ephemeral + key)
        self.enc, self.dec, self.seed = CTR(key), CTR(key), AES(mac)
        mine, theirs = (first_nonce, answer_nonce) if first else (answer_nonce, first_nonce)
        self.out, self.inn = Hash(xor(mac, theirs) + sent), Hash(xor(mac, mine) + got)

    def _mac(self, h, seed):
        h.update(xor(self.seed.block(h.digest()[:16]), seed))
        return h.digest()[:16]

    def frame(self, data):
        """Write one frame. `data` is the message id and the payload, as they go over the wire."""
        head = self.enc(len(data).to_bytes(3, "big") + b"\xc2\x80\x80" + bytes(10))
        packet = head + self._mac(self.out, head)
        body = self.enc(data + bytes(-len(data) % 16))
        self.out.update(body)
        self._write(packet + body + self._mac(self.out, self.out.digest()[:16]))

    def read_frame(self, timeout=10):
        self.sock.settimeout(timeout)
        head = self._read(32)
        if self._mac(self.inn, head[:16]) != head[16:]:
            raise ValueError("wrong MAC in a frame header")
        size = int.from_bytes(self.dec(head[:16])[:3], "big")
        self.sock.settimeout(20)                     # in the middle of a frame, silence is an error
        body = self._read(size + -size % 16 + 16)
        self.inn.update(body[:-16])
        if self._mac(self.inn, self.inn.digest()[:16]) != body[-16:]:
            raise ValueError("wrong MAC in a frame")
        return self.dec(body[:-16])[:size]

    def send(self, code, payload):
        """`payload` is an RLP value (list), or bytes that go out as they are."""
        data = payload if isinstance(payload, (bytes, bytearray)) else rlp(payload)
        self.frame(rlp(code) + (compress(data) if self.snappy else data))

    def read(self, timeout=10):
        """The next message as (code, payload bytes). Answers a ping. Raises Closed on a Disconnect."""
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise TimeoutError("no answer")
            data = self.read_frame(left)
            code = data[0] if data[0] != 0x80 else 0
            at = 1
            if data[0] > 0x80:
                at = data[0] - 0x80 + 1
                code = int.from_bytes(data[1:at], "big")
            data = data[at:]
            if self.snappy:
                data = decompress(data)
            if code == PING:
                self.send(PONG, [])
            elif code == DISCONNECT:
                try:
                    r = unrlp(data)
                    r = int.from_bytes(r[0] if isinstance(r, list) and r else r or b"", "big")
                except (ValueError, IndexError, TypeError):
                    r = None
                raise Closed(f"disconnected: {REASONS.get(r, r)}", r)
            elif code != PONG:
                return code, data

    def greet(self, caps):
        self.send(HELLO, [5, b"neo", [[n.encode(), v] for n, v in caps], 0, raw(_mul(self.key))])
        code, data = self.read()
        if code != HELLO:
            raise ValueError(f"message {code} instead of Hello")
        version, name, theirs = unrlp(data)[:3]
        self.snappy = int.from_bytes(version, "big") >= 5
        self.hello = {"name": name.decode("utf-8", "replace"), "caps": [(c[0].decode(), int.from_bytes(c[1], "big")) for c in theirs]}
