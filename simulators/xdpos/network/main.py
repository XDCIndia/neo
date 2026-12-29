"""A private XDPoS V2 network of 4 validators. Every other XDPoS client in the run joins it.

Validators: `xdc` runs three. The fourth is another client that can validate, if the
run has one, so its blocks and votes are needed as soon as one XDC node stops.
Followers: one node of each other client. The network checks look at the validators only, and
every follower has checks of its own, so that one bad follower is not held against the others.

A partition is made by removing the peer links between two groups, not by stopping nodes: all
validators go on running and signing, which is the harder case for safety.
"""
import contextlib, time
from collections import Counter

from simlib import Fail, NotTested, RPCError, Simulation, chains, expect, num, wait_until
from simlib.eth import legacy_tx
from simlib.targets import cut, mesh, validator_env
from simlib.xdpos import addr, committed

sim = Simulation()
CHAIN = 20273


def network(ref, others):
    keys = chains.validator_keys()
    fourth = next((c for c in others if c.has("xdpos-validator")), ref)
    files = {"/genesis.json": chains.xdpos_genesis(keys, CHAIN, period=1, switch=0, step=2)}
    with suite.group("network launch") as g:
        vals = g.start_all([(c, files, validator_env(k, CHAIN)) for c, k in zip([ref] * 3 + [fourth], keys)])
        follow = [g.start(c, files, {"HIVE_NETWORK_ID": str(CHAIN)}) for c in others or [ref]]
        mesh(vals + follow)
        by = {chains.address(k): n.name for k, n in zip(keys, vals)}

        def reach(more, timeout, who):
            goal = max(n.head() for n in who) + more
            ok = wait_until(lambda: all(n.head() >= goal for n in who), timeout)
            expect(ok, f"block {goal} was not reached in {timeout}s; heads {heads(who)}")
            return goal

        def heads(who):
            return ", ".join(f"{n.name} {n.head()}" for n in who)

        def same_genesis():
            got = {n.name: n.block(0)["hash"] for n in vals}
            expect(len(set(got.values())) == 1, f"different genesis blocks: {got}")
            return got[ref.name]

        def agree(who=vals):
            n = min(x.head() for x in who) - 1
            for i in range(max(1, n - 10), n + 1):
                got = {f"{x.name}/{x.id[:4]}": (b["hash"], b["stateRoot"]) for x in who for b in [x.block(i)]}
                expect(len(set(got.values())) == 1, f"different block {i}: {got}")
            return f"{len(who)} nodes have the same blocks up to {n}"

        def follows(f):
            """The follower catches up with the validators and has their blocks."""
            goal = vals[2].head()
            ok = wait_until(lambda: f.head() >= goal, 25)
            expect(ok, f"{f.name} is at block {f.head()}, the validators at {vals[2].head()}")
            return agree([vals[2], f])

        def grows():
            # xOne waits 20 s before it signs, so that two nodes can never use one key at once.
            wait_until(lambda: min(n.head() for n in vals) >= 25, 70)
            return f"all validators passed block {reach(5, 30, vals)}"

        def final():
            got = {f"{n.name}/{n.id[:4]}": committed(n) for n in vals}
            expect(min(got.values()) > 0, f"no final block yet: {got}")
            expect(max(got.values()) - min(got.values()) <= 5, f"nodes disagree on the final block: {got}")
            return f"final blocks {got}"

        def everyone_proposes():
            end = vals[0].head()
            made = Counter(by[addr(vals[0].block(i)["miner"])] + " " + addr(vals[0].block(i)["miner"])[:8] for i in range(end - 11, end + 1))
            expect(len(made) == 4, f"only {len(made)} of 4 validators made the last 12 blocks: {dict(made)}")
            return dict(made)

        def final_for(f):
            a, b = committed(vals[2]), committed(f)
            expect(abs(a - b) <= 5, f"final block is {b}, the validators say {a}")
            return f"final block {b}, validators {a}"

        nonces = iter(range(100))

        def transfer(sender, who):
            """A transaction given to `sender` ends up in the state of every node in `who`."""
            to, n = "0x" + "46" * 20, next(nonces)
            raw, h = legacy_tx(chains.USER, CHAIN, n, to, 12345, gas_price=max(10**11, 2 * num(vals[2].rpc("eth_gasPrice"))))
            got = sender.rpc("eth_sendRawTransaction", raw)
            try:
                expect(got == h, f"transaction hash is {got}, expected {h}")
                for x in who:
                    r = wait_until(lambda: x.rpc("eth_getTransactionReceipt", h), 20)
                    expect(r, f"{x.name} has no receipt after 20s")
                    expect(num(r["status"]) == 1, f"{x.name}: the transaction failed")
                    bal = num(x.rpc("eth_getBalance", to, "latest"))
                    expect(bal == 12345 * (n + 1), f"{x.name}: balance {bal}, expected {12345 * (n + 1)}")
            except Fail:
                # Give it to a validator too, or the gap in the nonces would spoil the next check.
                with contextlib.suppress(RPCError):
                    vals[2].rpc("eth_sendRawTransaction", raw)
                raise
            return h

        def one_down():
            vals[0].pause()
            start = committed(vals[1])
            ok = wait_until(lambda: committed(vals[1]) >= start + 6, 75)
            expect(ok, f"finality stopped with 1 of 4 validators down: {start} -> {committed(vals[1])}")
            return f"final block {start} -> {ok and committed(vals[1])} with 3 of 4 validators; heads {heads(vals[1:])}"

        def two_down():
            if not vals[0].paused:
                vals[0].pause()
            vals[1].pause()
            time.sleep(4)                                  # what was already on its way
            first = committed(vals[2])
            time.sleep(16)
            now = committed(vals[2])
            expect(now <= first, f"blocks {first} -> {now} became final with only 2 of 4 validators")
            return f"final block stayed at {now}, as it must"

        def recover():
            for n in vals[:2]:
                if n.paused:
                    n.resume()
            goal = max(n.head() for n in vals[2:]) + 8
            ok = wait_until(lambda: all(n.head() >= goal for n in vals), 100)
            expect(ok, f"the network did not recover in 100s; heads {heads(vals)}")
            return agree()

        def final_chain(n, upto):
            return {i: n.block(i)["hash"] for i in range(max(1, upto - 15), upto + 1)}

        def heal(before):
            """Join the network again. What was final on any node must still be there."""
            mesh(vals + follow)
            goal = max(n.head() for n in vals) + 8
            ok = wait_until(lambda: all(n.head() >= goal for n in vals), 100)
            expect(ok, f"the network did not go on within 100s after the partition; heads {heads(vals)}")
            for n in vals:
                for owner, chain in before:
                    for i, h in chain.items():
                        got = n.block(i)["hash"]
                        expect(got == h, f"block {i} was final on {owner} as {h}, but {n.name}/{n.id[:4]} now has {got}")
            return agree()

        def split(left, right, during):
            """Cut `left` from `right`, run `during`, and always join them again. Followers stay with `right`."""
            wait_until(lambda: min(n.head() for n in vals) >= 10, 70)
            try:
                cut(left, right + follow)
                said = during()
                before = [(f"{n.name}/{n.id[:4]}", final_chain(n, committed(n))) for n in vals]
            except BaseException:
                mesh(vals + follow)
                raise
            return f"{said}; after joining again, {heal(before)}"

        def split_even():
            def during():
                time.sleep(4)                              # what was already on its way
                first = [committed(n) for n in vals]
                time.sleep(20)
                now = [committed(n) for n in vals]
                expect(now == first, f"final blocks {first} -> {now} with no side holding a quorum")
                return f"final blocks stayed at {now}"
            return split(vals[:2], vals[2:], during)

        def split_one():
            def during():
                time.sleep(4)
                alone, start = committed(vals[0]), committed(vals[1])
                ok = wait_until(lambda: committed(vals[1]) >= start + 6, 75)
                expect(ok, f"3 connected validators stopped making final blocks: {start} -> {committed(vals[1])}")
                expect(committed(vals[0]) <= alone, f"a validator without peers made blocks final: {alone} -> {committed(vals[0])}")
                return f"3 validators went from final block {start} to {committed(vals[1])}, the one alone stayed at {alone}"
            return split(vals[:1], vals[1:], during)

        def each_follower(*checks):
            for f in follow:
                for name, fn in checks:
                    suite.check(f, name, lambda: fn(f), "follower", also=[ref.arg])

        def network_checks(*checks):
            for name, fn in checks:
                suite.check(vals, name, fn, "validators")

        network_checks(("same genesis", same_genesis), ("network makes blocks", grows), ("blocks become final", final),
                       ("all validators propose", everyone_proposes), ("transaction reaches every validator", lambda: transfer(vals[0], vals)),
                       ("validators agree", agree))
        each_follower(("follower has the same blocks", follows), ("follower has the same final block", final_for),
                      ("transaction sent through the follower", lambda f: transfer(f, [vals[2], f])))
        network_checks(("finality with 1 of 4 down", one_down), ("no finality with 2 of 4 down", two_down), ("network recovers", recover),
                       ("1 of 4 cut off", split_one), ("network split 2 and 2", split_even))
        each_follower(("follower is right after the failures", follows))


def genesis_gas_limit(ref, ctype):
    """XDC lets block 1 set any gas limit (engine_v2 verifyHeader: `skip genesis block`)."""
    key = chains.validator_keys(1)[0]
    g = chains.xdpos_genesis([key], CHAIN + 1, period=1, switch=0, step=2)
    g["gasLimit"] = "0x47b760"
    with suite.group("gas limit launch", ctype.name) as grp:
        a = grp.start(ref, {"/genesis.json": g}, validator_env(key, CHAIN + 1))
        b = grp.start(ctype, {"/genesis.json": g}, {"HIVE_NETWORK_ID": str(CHAIN + 1)})
        mesh([a, b])

        def follows():
            if not wait_until(lambda: a.head() >= 3, 30):
                raise NotTested("the validator made no blocks")
            ok = wait_until(lambda: b.head() >= 3, 20)
            expect(ok, f"{b.name} stays at block {b.head()} while {a.name} is at {a.head()}. Block 1 moves the gas limit "
                       f"from {num(a.block(0)['gasLimit'])} to {num(a.block(1)['gasLimit'])}")
        suite.check(b, "block 1 may change the genesis gas limit", follows, "follower", also=[ref.arg])


with sim.suite("xdpos-network", "A private XDPoS V2 network under validator failures.") as suite:
    every = sim.clients("xdpos", "launch")
    ref = next((c for c in every if c.base == "xdc"), None)
    if not ref:
        t = suite.start_test("network launch")
        suite.end_test(t, "NOT TESTED", "needs the client `xdc` in this run")
    else:
        others = [c for c in every if c.name != ref.name]
        jobs = [lambda: network(ref, others)] + [lambda c=c: genesis_gas_limit(ref, c) for c in others]
        sim.each(jobs, lambda f: f())
