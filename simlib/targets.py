"""Starts a client the right way for a check that only needs a node to ask."""
import contextlib, time

from . import NotTested, RPCError, chains, wait_until
from .eth import legacy_tx


def mesh(nodes):
    """Tell every node about every other one. Discovery is off on test networks."""
    urls = [n.enode() for n in nodes]
    for i, n in enumerate(nodes):
        for j, u in enumerate(urls):
            if i != j:
                n.rpc("admin_addPeer", u)


def peer_ids(node):
    """Public keys of the connected peers, from their enode URLs."""
    return {p["enode"].split("//")[1].split("@")[0] for p in node.rpc("admin_peers")}


def cut(left, right):
    """Take away every link between two groups of nodes, and prove that none is left. This
    works with every driver. Discovery is off, so nodes only know the peers they were given."""
    urls = {n.id: n.enode() for n in left + right}
    key = lambda n: urls[n.id].split("//")[1].split("@")[0]

    def apart():
        pairs = [(a, b) for a in left for b in right] + [(b, a) for a in left for b in right]
        found = False
        for a, b in pairs:
            if key(b) in peer_ids(a):
                found = True
                a.rpc("admin_removePeer", urls[b.id])
        return not found

    for a in left:
        for b in right:                       # both ends, or the other one dials again
            for x, y in ((a, b), (b, a)):
                try:
                    x.rpc("admin_removePeer", urls[y.id])
                except RPCError as e:
                    raise NotTested(f"{x.name} cannot drop a peer: {e}")
    # Twice, with a pause: a node that still wants the link would have dialled by then.
    for _ in range(2):
        if not wait_until(apart, 20):
            raise NotTested("the two groups of nodes stay connected, so there is no partition to test")
        time.sleep(3)
    if not apart():
        raise NotTested("the two groups of nodes connect again, so there is no partition to test")


def validator_env(key, chain_id):
    return {"HIVE_NETWORK_ID": str(chain_id), "HIVE_XDPOS_PRIVATEKEY": f"{key:064x}", "HIVE_MINER": chains.address(key),
            "HIVE_TARGET_GAS_LIMIT": "42000000"}      # as in the genesis: validators with different targets reject each other's blocks


@contextlib.contextmanager
def running(suite, ctype):
    """A live endpoint as it is, or a fresh node on a test chain with every fork active."""
    if ctype.has("live"):
        with suite.client(ctype) as node:
            yield node
    elif not ctype.has("xdpos"):
        files = {"/genesis.json": chains.ethereum_genesis(last="osaka"), **chains.JWT_FILE}
        with suite.client(ctype, files, {"HIVE_NETWORK_ID": "20271"}) as node:
            yield node
    else:
        # XDC has no eth_call at block 0 and its forks come one after the other, so the chain must move.
        # One XDC node is the only validator. Any other client follows it.
        maker = next((c for c in suite.sim.clients("xdpos-validator", "launch") if c.base == "xdc"), None)
        with suite.group("client launch", ctype.name) as g:
            if not maker:
                raise NotTested("needs a block producer: add the client `xdc` to this run")
            key = chains.validator_keys(1)[0]
            files = {"/genesis.json": chains.xdpos_genesis([key], 20272, period=1, switch=0, step=2)}
            nodes = [g.start(maker, files, validator_env(key, 20272))]
            if ctype.name != maker.name:
                nodes.append(g.start(ctype, files, {"HIVE_NETWORK_ID": "20272"}))
                mesh(nodes)
            if not wait_until(lambda: nodes[0].head() >= 12, 60):
                raise NotTested("the block producer made no blocks")
            raw, _ = legacy_tx(chains.USER, 20272, 0, "0x" + "46" * 20, 1, gas_price=10**11)
            nodes[0].rpc("eth_sendRawTransaction", raw)      # so that there is a transaction to look up
            if not wait_until(lambda: nodes[-1].head() >= 17, 60):
                raise NotTested(f"the test chain did not reach block 17: heads {[n.head() for n in nodes]}")
            nodes[-1].needs = [maker.arg]
            yield nodes[-1]
