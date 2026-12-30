"""The move from XDPoS V1 to V2, live, on a private network of 4 validators.

XDC fixes the V1 epoch at 900 blocks, so V2 cannot start earlier than block 901. The first
blocks are therefore a recording (simlib/xdpos-v1-chain.rlp.gz, made by tools/record_v1.py),
which every validator imports and checks. The rest of V1, the switch and V2 happen live.

Validators: `xdc` runs three. The fourth is another client that can validate, if there is one.
Followers: one node of each other client. They get no recording and sync all of it.
"""
from simlib import Simulation, chains, expect, wait_until
from simlib.targets import mesh, validator_env
from simlib.xdpos import Certificate, addr, committed, committee

sim = Simulation()
SWITCH = chains.V1_SWITCH


def switch(ref, others):
    keys, genesis = chains.validator_keys(), chains.v1_genesis()
    fourth = next((c for c in others if c.has("xdpos-validator")), ref)
    full = {"/genesis.json": genesis, "/chain.rlp": chains.v1_blocks()}
    with suite.group("network launch") as g:
        vals = g.start_all([(c, full, validator_env(k, chains.V1_CHAIN)) for c, k in zip([ref] * 3 + [fourth], keys)])
        follow = [g.start(c, {"/genesis.json": genesis}, {"HIVE_NETWORK_ID": str(chains.V1_CHAIN)}) for c in others]
        recorded = {n.id: n.head() for n in vals}        # before they meet, so nobody could help them
        mesh(vals + follow)

        def heads(who):
            return ", ".join(f"{n.name} {n.head()}" for n in who)

        def reach(who, goal, timeout):
            ok = wait_until(lambda: all(n.head() >= goal for n in who), timeout)
            expect(ok, f"block {goal} was not reached in {timeout}s; heads {heads(who)}")

        def imported():
            low = min(recorded.values())
            expect(low > SWITCH - 50, f"the recorded V1 blocks were not all accepted: heads {list(recorded.values())}")
            return f"every validator accepted blocks 1 to {low}"

        def v1_goes_on():
            reach(vals, SWITCH, 150)
            b = vals[0].block(SWITCH)
            size = len(b["extraData"]) // 2 - 1
            expect(size == 32 + 20 * len(keys) + 65, f"block {SWITCH} is not a V1 checkpoint: extraData has {size} bytes")
            listed = {"0x" + b["extraData"][66 + 40 * i:106 + 40 * i].lower() for i in range(len(keys))}
            expect(listed == {chains.address(k) for k in keys}, f"the checkpoint lists {sorted(listed)}")
            return f"block {SWITCH} is a V1 checkpoint with all 4 validators"

        def first_v2():
            reach(vals, SWITCH + 3, 90)
            c = Certificate(vals[0].block(SWITCH + 1))
            expect((c.number, c.hash) == (SWITCH, vals[0].block(SWITCH)["hash"]), f"block {SWITCH + 1} certifies block {c.number}, {c.hash}")
            expect(not c.signatures, f"the certificate for the last V1 block has {len(c.signatures)} signatures; nobody can vote on V1 blocks")
            d = Certificate(vals[0].block(SWITCH + 2))
            expect(d.number == SWITCH + 1, f"block {SWITCH + 2} certifies block {d.number}")
            who = {addr(a) for a in d.signers() if a}
            expect(len(who) >= 3 and who <= {chains.address(k) for k in keys}, f"block {SWITCH + 1} was certified by {sorted(who)}")
            return f"block {SWITCH + 1} is V2, round {c.block_round}; {len(who)} validators voted for it"

        def final():
            ok = wait_until(lambda: min(committed(n) for n in vals) >= SWITCH + 5, 90)
            expect(ok, f"V2 blocks do not become final: {[committed(n) for n in vals]}, heads {heads(vals)}")
            return f"final blocks {[committed(n) for n in vals]}"

        def same_committee():
            want = {chains.address(k) for k in keys}
            for n in vals:
                got = set(committee(n)[0])
                expect(got == want, f"{n.name}: the committee is {sorted(got)}")
            return "the V1 validators are the V2 committee"

        def agree(who, timeout=30):
            goal = SWITCH + 6
            reach(who, goal, timeout)
            for i in (1, 450, SWITCH - 1, SWITCH, SWITCH + 1, SWITCH + 2, goal):
                got = {f"{x.name}/{x.id[:4]}": (b["hash"], b["stateRoot"]) for x in who for b in [x.block(i)]}
                expect(len(set(got.values())) == 1, f"different block {i}: {got}")
            return f"{len(who)} nodes have the same blocks on both sides of the switch"

        for name, fn in (("recorded V1 chain is accepted", imported), ("V1 goes on to the checkpoint", v1_goes_on),
                         ("first V2 block", first_v2), ("V2 blocks become final", final),
                         ("V2 committee", same_committee), ("validators agree across the switch", lambda: agree(vals))):
            suite.check(vals, name, fn, "validators")
        for f in follow:
            suite.check(f, "follower syncs across the switch", lambda: agree([vals[0], f], 90), "follower", also=[ref.arg])


with sim.suite("xdpos-switch", "XDPoS V1 to V2 on a private network.") as suite:
    every = sim.clients("xdpos", "launch")
    ref = next((c for c in every if c.base == "xdc"), None)
    if not ref:
        t = suite.start_test("network launch")
        suite.end_test(t, "NOT TESTED", "needs the client `xdc` in this run")
    else:
        sim.each([ref], lambda r: switch(r, [c for c in every if c.name != r.name]))
