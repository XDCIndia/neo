"""Checks Merkle Patricia proofs, as eth_getProof returns them. The root decides, not another client."""
from simlib.eth import keccak, rlp, unrlp

EMPTY_ROOT = keccak(rlp(b""))
EMPTY_CODE = keccak(b"")


class BadProof(ValueError):
    pass


def nibbles(data):
    return [n for b in data for n in (b >> 4, b & 15)]


def prove(root, key, proof):
    """The value at keccak(key) under `root`, or None if the proof shows that there is none.
    `proof` is the list of encoded nodes from the root down. BadProof if it proves neither."""
    if root == EMPTY_ROOT:
        return None                               # an empty trie holds nothing; clients send [] or the empty node
    path, want = nibbles(keccak(key)), root
    left = list(proof)
    node = None
    while True:
        if node is None:                          # the next node is named by its hash
            if not left:
                raise BadProof("the proof ends too early")
            raw = left.pop(0)
            if keccak(raw) != want:
                raise BadProof(f"a node has hash 0x{keccak(raw).hex()}, its parent says 0x{want.hex()}")
            try:
                node = unrlp(raw)
            except (ValueError, IndexError) as e:
                raise BadProof(f"a node is not valid RLP: {e}")
        if not isinstance(node, list) or len(node) not in (2, 17):
            raise BadProof("a node is no branch, extension or leaf")
        if len(node) == 17:
            if not path:
                return node[16] or None
            child, path = node[path[0]], path[1:]
        else:
            if not isinstance(node[0], bytes) or not node[0] or node[0][0] >> 4 > 3:
                raise BadProof("a node has a broken path")
            head = nibbles(node[0])
            part = head[1:] if head[0] & 1 else head[2:]
            if head[0] & 2:                       # leaf
                return node[1] if part == path else None
            if path[:len(part)] != part:
                return None
            child, path = node[1], path[len(part):]
        if child == b"":
            return None
        if isinstance(child, list):               # shorter than 32 bytes, so it stands inside its parent
            node = child
        elif len(child) == 32:
            node, want = None, child
        else:
            raise BadProof("a link is neither a hash nor a node")
