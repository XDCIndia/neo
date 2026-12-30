"""The `eth` protocol over simlib.rlpx, with the messages that XDPoS adds."""
from . import Fail
from .eth import keccak, rlp, sign, unrlp
from .rlpx import BASE, Peer

STATUS, GET_HEADERS, HEADERS = 0, 3, 4
VOTE, TIMEOUT, SYNC_INFO = 0xE0, 0xE1, 0xE2
VERSIONS = (62, 63, 64, 65, 66, 67, 68, 100, 164, 165, 166)            # those with the status layout below
WITH_ID = (66, 67, 68, 166)                                             # requests have a number


def integer(b):
    return int.from_bytes(b, "big")


class Eth(Peer):
    """`status` is what the other side said. join() answers with a copy of it, so no fork id has to be worked out."""

    @classmethod
    def join(cls, enode, change=None, **kw):
        p = cls.dial(enode, [("eth", v) for v in VERSIONS], **kw)
        try:
            p.version = max((v for n, v in p.hello["caps"] if n == "eth" and v in VERSIONS), default=0)
            if not p.version:
                raise Fail(f"no common version of the eth protocol. It offers {p.hello['caps']}")
            code, data = p.read()
            if code != BASE + STATUS:
                raise Fail(f"message {code} instead of Status")
            s = unrlp(data)
            p.status = {"version": integer(s[0]), "network": integer(s[1]), "td": integer(s[2]), "head": s[3], "genesis": s[4]}
            p.send(BASE + STATUS, change(list(s)) if change else s)
        except BaseException:
            p.close()
            raise
        return p

    def tell(self, code, payload):
        self.send(BASE + code, payload)

    def ask(self, code, query, reply, timeout=10):
        """Send a request and wait for its answer. Other messages in between are dropped."""
        self.tell(code, [77, query] if self.version in WITH_ID else query)
        while True:
            got, data = self.read(timeout)
            if got == BASE + reply:
                items = unrlp(data)
                return items[1] if self.version in WITH_ID else items

    def headers(self, first, count):
        return self.ask(GET_HEADERS, [first, count, 0, 0], HEADERS)


# --------------------------------------------------------------- XDPoS V2: core/types/consensus_v2.go in the XDC client

def signature(digest, key):
    odd, r, s = sign(digest, key)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([odd])


def info(block_hash, rnd, number):
    return [bytes.fromhex(block_hash[2:]), rnd, number]


def vote(key, block, gap):
    return [block, signature(keccak(rlp([block, gap])), key), gap]


def timeout(key, rnd, gap):
    return [rnd, signature(keccak(rlp([rnd, gap])), key), gap]


def quorum_cert(keys, block, gap):
    return [block, [vote(k, block, gap)[1] for k in keys], gap]


def timeout_cert(keys, rnd, gap):
    return [rnd, [timeout(k, rnd, gap)[1] for k in keys], gap]
