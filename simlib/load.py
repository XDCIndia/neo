"""Sends transactions at a steady rate and finds out what became of each one.

The rate does not depend on the answers, but there is a limit on what may be pending, so a chain
that stops also stops the sender. A transaction is `final` (it has a receipt), `refused` (the client
said no, and its nonce is used again) or `unknown` (no clear answer: it may appear or not).
"""
import collections, threading, time

from . import RPCError, TransportError, chains, num, wait_until
from .eth import address, legacy_tx, test_key


def gas_price(node):
    return max(10**11, 2 * num(node.rpc("eth_gasPrice")))


class Load:
    def __init__(self, nodes, chain_id, wallets=4, per_second=1.0, max_pending=40, count=0, seed="load"):
        self.nodes, self.chain_id, self.per_second, self.max_pending, self.count = nodes, chain_id, per_second, max_pending, count
        self.keys = [test_key(f"{seed} wallet {i}") for i in range(wallets)]
        self.next, self.free = [0] * wallets, [[] for _ in range(wallets)]      # next nonce; nonces that came back
        self.sent, self.stop, self.lock = {}, threading.Event(), threading.Lock()
        self.price, self.late, self.thread = 10**11, 0, None

    def fund(self, node, nonce=0, timeout=40):
        """Give each wallet money from the rich test account. Returns the next nonce of that account."""
        self.price, last = gas_price(node), None
        for i, k in enumerate(self.keys):
            raw, last = legacy_tx(chains.USER, self.chain_id, nonce + i, address(k), 10**21, gas_price=self.price)
            node.rpc("eth_sendRawTransaction", raw)
        if not wait_until(lambda: node.rpc("eth_getTransactionReceipt", last), timeout):
            raise TransportError(f"the wallets got no money within {timeout}s")
        return nonce + len(self.keys)

    def __enter__(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.thread.join(15)

    def pending(self):
        with self.lock:
            return sum(t["state"] == "pending" for t in self.sent.values())

    def run(self):
        start, n = time.time(), 0
        while not self.stop.is_set() and (not self.count or n < self.count):
            wait = start + n / self.per_second - time.time()
            if wait > 0 and self.stop.wait(wait):
                break
            if n % 5 == 0:
                self.look()
            if self.pending() >= self.max_pending:
                self.late += 1
                start += 0.5                          # the plan moves on, without a burst later
                self.stop.wait(0.5)
                self.look()
                continue
            self.send(n)
            n += 1

    def send(self, n):
        w = n % len(self.keys)
        nonce = self.free[w].pop(0) if self.free[w] else self.next[w]
        to = "0x" + (0xAA << 152 | n + 1).to_bytes(20, "big").hex()        # a new receiver for each one
        raw, h = legacy_tx(self.keys[w], self.chain_id, nonce, to, n + 1, gas_price=self.price)
        t = {"wallet": w, "nonce": nonce, "to": to, "value": n + 1, "raw": raw, "state": "pending", "at": time.time()}
        node = self.nodes[n % len(self.nodes)]
        try:
            node.rpc("eth_sendRawTransaction", raw, timeout=4, tries=1)
        except RPCError as e:
            if "already known" not in e.message.lower():
                t["state"], t["why"] = "refused", e.message
                self.free[w] = sorted(self.free[w] + [nonce])
        except TransportError as e:
            t["state"], t["why"] = "unknown", str(e)
        if t["state"] != "refused":
            self.next[w] = max(self.next[w], nonce + 1)
        with self.lock:
            self.sent[h] = t

    def look(self):
        """Ask for receipts of the oldest open transactions."""
        with self.lock:
            open_ = [h for h, t in self.sent.items() if t["state"] in ("pending", "unknown")][:20]
        for h in open_:
            for node in self.nodes:
                try:
                    r = node.rpc("eth_getTransactionReceipt", h, timeout=4, tries=1)
                except (RPCError, TransportError):
                    continue
                if r:
                    self.sent[h].update(state="final", took=round(time.time() - self.sent[h]["at"], 1))
                    break

    def settle(self, timeout=60):
        """Send everything that is still open to every node again: a node that was down lost its pool."""
        end = time.time() + timeout
        while time.time() < end:
            self.look()
            with self.lock:
                left = [t for t in self.sent.values() if t["state"] in ("pending", "unknown")]
            if not left:
                return
            for t in left[:40]:
                for node in self.nodes:
                    try:
                        node.rpc("eth_sendRawTransaction", t["raw"], timeout=4, tries=1)
                    except (RPCError, TransportError):
                        pass
            time.sleep(2)

    def places(self, node):
        """Where this node has each transaction: hash -> (block hash, status), or None."""
        out = {}
        for h in self.sent:
            r = node.rpc("eth_getTransactionReceipt", h)
            out[h] = (r["blockHash"], num(r["status"])) if r else None
        return out

    def tally(self):
        return dict(collections.Counter(t["state"] for t in self.sent.values()))


def judge(sent, places):
    """What is wrong with the transactions, as text. `places`: node name -> Load.places()."""
    bad = []
    for h, t in sent.items():
        where = {n: p.get(h) for n, p in places.items()}
        if len(set(where.values())) > 1:
            bad.append(f"{h} is not in the same place on all nodes: {where}")
        elif t["state"] == "final" and None in where.values():
            bad.append(f"{h} had a receipt and lost it")
        elif t["state"] == "refused" and any(where.values()):
            bad.append(f"{h} was refused ({t.get('why')}) and is in a block")
        elif t["state"] == "pending":
            bad.append(f"{h} was accepted and never got into a block (wallet {t['wallet']}, nonce {t['nonce']})")
        elif any(p and p[1] != 1 for p in where.values()):
            bad.append(f"{h} failed; a plain transfer must not")
    return bad
