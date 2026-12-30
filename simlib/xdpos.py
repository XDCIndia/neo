"""Reading XDPoS V2 data. See the XDC client's core/types/consensus_v2.go for the layout."""
from . import Fail, RPCError, expect, num
from .eth import keccak, recover, rlp, unrlp


def field(obj, *names):
    """A reply field by name, ignoring case and underscores. Whether clients spell the
    fields alike is the differential simulator's business, not that of the checks here."""
    flat = {k.lower().replace("_", ""): v for k, v in obj.items()}
    for n in names:
        if n.lower() in flat:
            return flat[n.lower()]
    raise Fail(f"no field {' or '.join(names)} in the reply: {', '.join(obj)}")


def addr(a):
    a = a.lower()
    return "0x" + a[-40:]


class Certificate:
    """The quorum certificate that a V2 block carries for its parent."""

    def __init__(self, block):
        extra = bytes.fromhex(block["extraData"][2:])
        if not extra or extra[0] != 2:
            raise ValueError(f"block {num(block['number'])} is not a V2 block")
        rnd, qc = unrlp(extra[1:])
        info, sigs, gap = qc
        self.block_round = int.from_bytes(rnd, "big")
        self.hash, self.round, self.number = "0x" + info[0].hex(), int.from_bytes(info[1], "big"), int.from_bytes(info[2], "big")
        self.signatures, self.gap = sigs, int.from_bytes(gap, "big")
        self.digest = keccak(rlp([info, gap]))

    def signers(self):
        return [recover(self.digest, s) for s in self.signatures]


def committee(node, n="latest"):
    r = node.rpc("XDPoS_getMasternodesByNumber", hex(n) if isinstance(n, int) else n)
    return [addr(a) for a in field(r, "Masternodes") or []], [addr(a) for a in field(r, "Penalty") or []], r


def final_block(reply):
    """(number, hash), or None if there is none yet: XDC then answers with an error text and a number below zero."""
    n = num(field(reply, "Number", "blockNumber"))
    if n < 0 or reply.get("Error"):
        return None
    return n, field(reply, "Hash").lower()


def committed(node):
    """Number of the newest final block, 0 if there is none yet."""
    try:
        found = final_block(node.rpc("XDPoS_getV2BlockByNumber", "committed"))
        return found[0] if found else 0
    except RPCError as e:
        if "not found" in e.message:
            return 0
        raise


def honest(blocks, committee, jump):
    """Every certificate holds a quorum of committee members and nobody else, and the round never leaps."""
    from .history import quorum
    committee, rounds = {addr(a) for a in committee}, []
    for b in blocks:
        c, n = Certificate(b), num(b["number"])
        who = {addr(s) if s else "nobody" for s in c.signers()}
        expect(not who - committee, f"the certificate in block {n} has signatures of {', '.join(sorted(who - committee))}, not in the committee")
        expect(len(who) >= quorum(len(committee)), f"the certificate in block {n} has only {len(who)} different signers")
        rounds.append(c.block_round)
    expect(max(rounds) < rounds[0] + jump, f"the round jumped from {rounds[0]} to {max(rounds)}: a forged certificate was believed")
    return f"blocks {num(blocks[0]['number'])} to {num(blocks[-1]['number'])} have honest certificates, rounds {rounds[0]} to {max(rounds)}"
