"""Transactions that break one rule each. A client that takes one may build a block that others refuse.

Only cases that can never become valid are a FAIL when accepted. Each refused transaction must
also be unknown to the client afterwards, and a correct one must still go through at the end.
Only clients that neo started are tested: this writes to the chain.
"""
from simlib import Fail, RPCError, Simulation, Unsupported, chains, num, wait_until
from simlib.eth import N, address, authorization, keccak, legacy_tx, rlp, test_key, typed_tx, unrlp
from simlib.targets import running

sim = Simulation()
TO = "0x" + "35" * 20
KEY = chains.USER


def cases(chain, nonce, price, limit):
    """name -> raw transaction. Every other field is right, so there is one reason to refuse."""
    ok = dict(value=1, gas=21000)
    legacy = lambda **k: legacy_tx(KEY, k.pop("chain", chain), nonce, k.pop("to", TO), gas_price=k.pop("price", price), **{**ok, **k})[0]
    typed = lambda **k: typed_tx(KEY, k.pop("chain", chain), nonce, k.pop("to", TO), **{**ok, "fee_cap": price, "tip": 1, **k})[0]
    good = bytes.fromhex(legacy()[2:])

    def edit(raw, change):
        """Decode a transaction, change its fields, and encode it again."""
        raw = bytes.fromhex(raw[2:])
        head = raw[:1] if raw[0] < 0xC0 else b""
        body = unrlp(raw[len(head):])
        change(body)
        return "0x" + (head + rlp(body)).hex()

    def high_s(b):
        b[-1] = N - int.from_bytes(b[-1], "big")
        b[-3] = b"\1" if b[-3] == b"" else b""

    def put(i, v):
        return lambda b: b.__setitem__(i, v)
    out = {
        "wrong chain id": legacy(chain=chain + 1),
        "less gas than a transfer costs": legacy(gas=20999),
        "no gas": legacy(gas=0),
        "more gas than a block has": legacy(gas=100 * limit),
        "less gas than the data costs": legacy(gas=21000, data=b"\1" * 100),
        "more value than 2**256": edit(legacy(), put(4, 2**256)),
        "initcode over the limit": legacy(to="", gas=8_000_000, data=b"\0" * 49153),
        "cut short": "0x" + good[:-1].hex(),
        "bytes after the end": "0x" + good.hex() + "00",
        "number with a leading zero": edit(legacy(), put(2, b"\0" + (21000).to_bytes(2, "big"))),
        "address of 19 bytes": edit(legacy(), put(3, b"\x35" * 19)),
        "r is zero": edit(legacy(), put(7, b"")),
        "s is the group order": edit(legacy(), put(8, N)),
        "empty": "0x",
        "unknown type": "0x7e" + good.hex()}
    new = {
        "EIP-1559: tip above the fee cap": typed(tip=price + 1),
        "EIP-1559: wrong chain id": typed(chain=chain + 1),
        "EIP-1559: high s": edit(typed(), high_s),
        "EIP-1559: y parity of 2": edit(typed(), put(-3, 2)),
        "EIP-7702: no authorization": typed(auths=[], gas=100000),
        "EIP-7702: creates a contract": typed(to="", auths=[authorization(test_key("a"), chain, TO, 0)], gas=100000)}
    return out, new


def send(node, raw):
    """Why the client refuses it, or None."""
    try:
        node.rpc("eth_sendRawTransaction", raw)
    except RPCError as e:
        if e.no_method:
            raise
        return e.message
    return None


def known_to(node, h):
    try:
        return node.rpc("eth_getTransactionByHash", h)
    except RPCError as e:
        if "indexing" in e.message:           # geth looks in its pool first, and says this of all others on a new chain
            return None
        raise


def refuse(node, raw, known):
    why = send(node, raw)
    h = "0x" + keccak(bytes.fromhex(raw[2:])).hex()
    if why is None:
        raise Fail(f"the client took it: {raw[:300]}")
    # Type not known at all is the same refusal for each case, and says nothing about the rule.
    if known and why == known:
        raise Unsupported(f"the client refuses every transaction of this type: {why}")
    if known_to(node, h):
        raise Fail(f"refused ({why}), but the client still knows the transaction {h}")
    return f"refused: {why}"


def still_works(node, chain, price):
    nonce = num(node.rpc("eth_getTransactionCount", address(KEY), "pending"))
    raw, h = legacy_tx(KEY, chain, nonce, TO, 1, gas_price=price)
    why = send(node, raw)
    if why:
        raise Fail(f"a correct transaction is refused after the bad ones: {why}")
    if not wait_until(lambda: node.rpc("eth_getTransactionByHash", h), 10):
        raise Fail(f"the client took {h} and does not know it")
    return f"{h}, nonce {nonce}"


def test(ctype):
    with running(suite, ctype) as node:
        chain, price = num(node.rpc("eth_chainId")), max(10**11, 2 * num(node.rpc("eth_gasPrice")))
        nonce = num(node.rpc("eth_getTransactionCount", address(KEY), "latest"))
        old, new = cases(chain, nonce, price, num(node.block()["gasLimit"]))
        # A type that the client lacks: what does it say to a transaction that is only of that type?
        types = {k: send(node, "0x0" + t + "c0") for k, t in (("EIP-1559", "2"), ("EIP-7702", "4"))}
        control = send(node, "0x7ec0")
        for name, raw in old.items():
            suite.check(node, name, lambda: refuse(node, raw, None), "always invalid", repro=node.curl("eth_sendRawTransaction", raw) if len(raw) < 1000 else "")
        for name, raw in new.items():
            known = control if types[name.split(":")[0]] == control else None
            suite.check(node, name, lambda: refuse(node, raw, known), "typed", repro=node.curl("eth_sendRawTransaction", raw))
        suite.check(node, "a correct transaction still works", lambda: still_works(node, chain, price), "control")


with sim.suite("txpool-invalid", "Transactions that break one rule each. All must be refused.") as suite:
    sim.each([c for c in sim.clients("eth1", "launch")], test)
