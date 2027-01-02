"""The Engine API from the side of the consensus client: build, import, choose a head, and change
a payload in one place so that its hash is right again."""
import hashlib, json, time

from . import Fail, chains, expect
from .eth import keccak, rlp

ZERO = "0x" + "0" * 64

root = lambda n: "0x" + f"{n:064x}"
raw = lambda s: bytes.fromhex(s[2:])
qty = lambda s: int(s, 16)
EMPTY_UNCLES = keccak(rlp([]))


def _nibbles(key):
    return [n for b in key for n in (b >> 4, b & 15)]


def _compact(path, leaf):
    flag = 2 * leaf + len(path) % 2
    path = [flag] + ([] if len(path) % 2 else [0]) + path
    return bytes(path[i] << 4 | path[i + 1] for i in range(0, len(path), 2))


def _node(items):
    """An MPT node as nested lists. `items`: (nibbles, value) pairs, all paths different."""
    if len(items) == 1:
        return [_compact(items[0][0], True), items[0][1]]
    first, last = items[0][0], items[-1][0]
    same = 0
    while same < min(len(first), len(last)) and first[same] == last[same]:
        same += 1
    if same:
        return [_compact(first[:same], False), _ref(_node([(p[same:], v) for p, v in items]))]
    out = [b""] * 17
    for n in range(16):
        part = [(p[1:], v) for p, v in items if p and p[0] == n]
        if part:
            out[n] = _ref(_node(part))
    out[16] = next((v for p, v in items if not p), b"")
    return out


def _ref(node):
    enc = rlp(node)
    return node if len(enc) < 32 else keccak(enc)


def list_root(values):
    """Root of a list as Ethereum stores transactions and withdrawals: key is rlp(index)."""
    if not values:
        return keccak(rlp(b""))
    return keccak(rlp(_node(sorted((_nibbles(rlp(i)), v) for i, v in enumerate(values)))))


def requests_hash(requests):
    return hashlib.sha256(b"".join(hashlib.sha256(raw(r)).digest() for r in requests if len(r) > 4)).digest()


def header(p):
    """The fields of the block header that belongs to a payload, in order."""
    e = p["executionPayload"]
    out = [raw(e["parentHash"]), EMPTY_UNCLES, raw(e["feeRecipient"]), raw(e["stateRoot"]),
           list_root([raw(t) for t in e["transactions"]]), raw(e["receiptsRoot"]), raw(e["logsBloom"]), 0, qty(e["blockNumber"]),
           qty(e["gasLimit"]), qty(e["gasUsed"]), qty(e["timestamp"]), raw(e["extraData"]), raw(e["prevRandao"]), b"\0" * 8, qty(e["baseFeePerGas"])]
    if "withdrawals" in e:
        out.append(list_root([rlp([qty(w["index"]), qty(w["validatorIndex"]), raw(w["address"]), qty(w["amount"])]) for w in e["withdrawals"]]))
    if "blobGasUsed" in e:
        out += [qty(e["blobGasUsed"]), qty(e["excessBlobGas"]), raw(p["beacon"])]
    if p.get("executionRequests") is not None:
        out.append(requests_hash(p["executionRequests"]))
    return out


def block_hash(p):
    return "0x" + keccak(rlp(header(p))).hex()


def changed(p, **fields):
    """A copy with other fields and the hash that fits them."""
    p = json.loads(json.dumps(p))
    p["executionPayload"].update(fields)
    p["executionPayload"]["blockHash"] = block_hash(p)
    return p


def status(client, r, want, what):
    expect(r["status"] == want, f"{client.name}: {what} is {r['status']}, expected {want} ({r.get('validationError')})")


class Client:
    """A node, seen from its consensus client. Prague rules."""

    def __init__(self, node, fork=4):
        self.node, self.name, self.fork = node, node.name, fork

    def call(self, method, *params):
        return self.node.engine(method, *params, secret=chains.JWT)

    def new(self, p):
        return self.call(f"engine_newPayloadV{self.fork}", p["executionPayload"], [], p["beacon"], p.get("executionRequests") or [])

    def head(self, h, attrs=None, safe=None, final=None):
        """Without `final` nothing is finalized (the zero hash): a client may refuse to leave a finalized block."""
        return self.call("engine_forkchoiceUpdatedV3", {"headBlockHash": h, "safeBlockHash": safe or ZERO, "finalizedBlockHash": final or ZERO}, attrs)

    def build(self, parent, number, ready=lambda p: True, coinbase="0x" + "aa" * 20):
        """A payload that `ready` accepts. getPayload ends the building, so a payload that
        came too early is thrown away and a new one, one second later, is asked for."""
        for late in range(4):
            attrs = {"timestamp": hex(number * 12 + late), "prevRandao": root(number), "suggestedFeeRecipient": coinbase,
                     "withdrawals": [{"index": hex(number), "validatorIndex": "0x1", "address": "0x" + "bb" * 20, "amount": "0x1"}],
                     "parentBeaconBlockRoot": root(number + 1000)}
            r = self.head(parent, attrs)
            expect(r["payloadStatus"]["status"] == "VALID", f"{self.name}: forkchoiceUpdated says {r['payloadStatus']}")
            expect(r.get("payloadId"), f"{self.name}: no payloadId")
            time.sleep(1 + late)
            p = self.call(f"engine_getPayloadV{self.fork}", r["payloadId"])
            if ready(p):
                return {**p, "beacon": attrs["parentBeaconBlockRoot"]}
        raise Fail(f"{self.name}: no payload had the transaction, after 4 tries")

    def adopt(self, p, what="a payload"):
        """Import a payload and make it the head."""
        h = p["executionPayload"]["blockHash"]
        status(self, self.new(p), "VALID", what)
        status(self, self.head(h)["payloadStatus"], "VALID", f"{what} as head")

    def chain(self, parent, first, count, txs=None, **kw):
        """Build and adopt `count` blocks. `txs`: block number -> raw transactions that it must hold."""
        out = []
        self.head(parent)          # as a consensus client does: some pools take no transaction before the first head
        for n in range(first, first + count):
            want = (txs or {}).get(n, [])
            for t in want:
                self.node.rpc("eth_sendRawTransaction", t)
            p = self.build(parent, n, lambda p: set(want) <= set(p["executionPayload"]["transactions"]), **kw)
            self.adopt(p, f"own block {n}")
            parent = p["executionPayload"]["blockHash"]
            out.append(p)
        return out
