"""Starts a client the right way for a check that only needs a node to ask."""
import contextlib

from . import NotTested, chains, wait_until
from .eth import legacy_tx


def mesh(nodes):
    """Tell every node about every other one. Discovery is off on test networks."""
    urls = [n.enode() for n in nodes]
    for i, n in enumerate(nodes):
        for j, u in enumerate(urls):
            if i != j:
                n.rpc("admin_addPeer", u)


def validator_env(key, chain_id):
    return {"HIVE_NETWORK_ID": str(chain_id), "HIVE_XDPOS_PRIVATEKEY": f"{key:064x}", "HIVE_MINER": chains.address(key)}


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
