"""Sends real transactions on public test networks. It spends the money of the account that you give.

    NEO_PUBLIC_KEY=<hex key> python3 neo.py --sim features/public --client xdc-apothem --set spend=yes

Without both the key and spend=yes nothing is sent. Networks with real value are always refused.
The key stays in the environment: it is never written to a log, a result or a request.
"""
import os

from simlib import Fail, NotTested, RPCError, Simulation, expect, num, wait_until
from simlib.eth import address, legacy_tx, typed_tx

sim = Simulation()
KEY, SPEND = os.environ.get("NEO_PUBLIC_KEY", ""), sim.setting("spend", "no") == "yes"
TESTNETS = {51: "XDC Apothem", 11155111: "Sepolia", 560048: "Hoodi", 10143: "Monad testnet", 84532: "Base Sepolia", 421614: "Arbitrum Sepolia"}
MOST = 10**16                       # wei that one test may cost, fee included


def send(node, make):
    key = int(KEY, 16)
    me, chain = address(key), num(node.rpc("eth_chainId"))
    if chain not in TESTNETS:
        raise NotTested(f"chain {chain} is not on the list of test networks")
    price = num(node.rpc("eth_gasPrice")) * 2
    if price * 30000 > MOST:
        raise NotTested(f"the gas price {price} is too high")
    have = num(node.rpc("eth_getBalance", me, "latest"))
    if have < price * 30000:
        raise NotTested(f"{me} has {have} wei on {TESTNETS[chain]}, too little")
    raw, h = make(key, chain, num(node.rpc("eth_getTransactionCount", me, "pending")), me, price)
    node.rpc("eth_sendRawTransaction", raw)
    r = wait_until(lambda: node.rpc("eth_getTransactionReceipt", h), 120, 3)
    if not r:
        raise Fail(f"{h} was accepted and has no receipt after 120s")
    expect(num(r["status"]) == 1 and num(r["gasUsed"]) == 21000, f"receipt: {r}")
    return f"{h} in block {num(r['blockNumber'])} of {TESTNETS[chain]}"


def test(ctype):
    with suite.client(ctype) as node:
        for name, make in (("plain transfer", lambda k, c, n, to, p: legacy_tx(k, c, n, to, 1, gas_price=p)),
                           ("EIP-1559 transfer", lambda k, c, n, to, p: typed_tx(k, c, n, to, 1, fee_cap=p, tip=min(p, 10**9)))):
            def run():
                if not (KEY and SPEND):
                    raise NotTested("this spends money: set NEO_PUBLIC_KEY and --set spend=yes")
                try:
                    return send(node, make)
                except RPCError as e:
                    if "type not supported" in e.message.lower():
                        raise NotTested(f"the network does not take this type: {e}")
                    raise
            suite.check(node, name, run, "public")


with sim.suite("public", "Funded transactions on public test networks.") as suite:
    sim.each(sim.clients("live"), test)
