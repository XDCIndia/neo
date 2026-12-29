"""Official tests of the kind `blockchain_tests_engine`: payloads for the Engine API, right and wrong ones.

    python3 neo.py --sim ethereum/blocktest --client go-ethereum --fixtures $(python3 neo.py fixtures tests@v21.0.3 --only blockchain_tests_engine/for_prague)

Tests with the same genesis share a node, so most of the time goes into tests and not into starts.
Settings: seconds=60 (for each folder; 0 is no limit)  strict=no (yes: a refusal for another reason is a FAIL).
"""
import collections, json, os, re, time

from simlib import Fail, RPCError, Simulation, Unclear, chains
from simlib.forks import genesis

sim = Simulation()
ROOT = os.environ.get("NEO_FIXTURES", "")
SECONDS, STRICT = sim.setting("seconds", 60.0), sim.setting("strict", "no") == "yes"
# What clients write when they refuse a block, for the exceptions that tests name most often.
REASONS = {
    "NONCE_MISMATCH_TOO_LOW": r"nonce.*too low|nonce.*(mismatch|invalid)|invalid.*nonce", "NONCE_MISMATCH_TOO_HIGH": r"nonce.*too high|nonce.*(mismatch|invalid)|invalid.*nonce",
    "NONCE_IS_MAX": r"nonce", "INSUFFICIENT_ACCOUNT_FUNDS": r"insufficient|funds|balance|upfront|afford",
    "INTRINSIC_GAS_TOO_LOW": r"intrinsic|gas.*(low|below)|floor", "INTRINSIC_GAS_BELOW_FLOOR_GAS_COST": r"floor|intrinsic",
    "INSUFFICIENT_MAX_FEE_PER_GAS": r"fee.*(less|below|low)|base ?fee", "PRIORITY_GREATER_THAN_MAX_FEE_PER_GAS": r"priority|tip",
    "GAS_ALLOWANCE_EXCEEDED": r"gas limit|gas.*(exceed|reached|allowance)", "INITCODE_SIZE_EXCEEDED": r"init ?code",
    "SENDER_NOT_EOA": r"eoa|sender.*code|code.*sender", "INVALID_STATE_ROOT": r"state ?root|merkle root", "INVALID_GAS_USED": r"gas ?used",
    "INCORRECT_BLOB_GAS_USED": r"blob.*gas", "INCORRECT_EXCESS_BLOB_GAS": r"excess|blob", "INVALID_REQUESTS": r"requests?", "INVALID_BLOCK_HASH": r"hash",
    "TYPE_3_TX_ZERO_BLOBS": r"blob", "TYPE_3_TX_BLOB_COUNT_EXCEEDED": r"blob", "TYPE_3_TX_CONTRACT_CREATION": r"blob|creat", "TYPE_4_EMPTY_AUTHORIZATION_LIST": r"auth",
    "TYPE_4_TX_CONTRACT_CREATION": r"set ?code|auth|creat|7702"}


def folders():
    out = {}
    for cur, dirs, files in os.walk(ROOT):
        dirs.sort()
        js = sorted(os.path.join(cur, f) for f in files if f.endswith(".json"))
        if js and not os.path.basename(cur).startswith("."):
            out.setdefault(os.path.relpath(cur, ROOT).replace(os.sep, "/"), []).extend(js)
    return out


def reason_fits(want, got):
    """None where neo has no words for the exception."""
    known = [REASONS[n] for n in (x.rpartition(".")[2] for x in want.split("|")) if n in REASONS]
    return any(re.search(k, got or "", re.I) for k in known) if known else None


def play(node, t):
    """One test. Returns a note about a refusal for a surprising reason."""
    note, before = "", node.block()["hash"]
    for i, p in enumerate(t["engineNewPayloads"]):
        want_error = p.get("validationError")
        try:
            r = node.engine(f"engine_newPayloadV{p['newPayloadVersion']}", *p["params"], secret=chains.JWT)
        except RPCError as e:
            if e.no_method:
                raise
            if p.get("errorCode") is None and not want_error:
                raise Fail(f"payload {i + 1}: {e}")
            if p.get("errorCode") is not None and int(p["errorCode"]) != e.code:
                raise Fail(f"payload {i + 1}: error {e.code}, expected {p['errorCode']}")
            continue
        if p.get("errorCode") is not None:
            raise Fail(f"payload {i + 1}: {r['status']}, expected error {p['errorCode']}")
        want = "INVALID" if want_error else "VALID"
        if r["status"] != want and not (want_error and r["status"] == "INVALID_BLOCK_HASH"):
            raise Fail(f"payload {i + 1}: {r['status']} ({r.get('validationError')}), expected {want} {want_error or ''}")
        if want_error and reason_fits(want_error, r.get("validationError")) is False:
            note = f"payload {i + 1}: refused with {r.get('validationError')!r}, expected {want_error}"
            if STRICT:
                raise Fail(note)
        if not want_error:
            h = p["params"][0]["blockHash"]
            r = node.engine(f"engine_forkchoiceUpdatedV{p['forkchoiceUpdatedVersion']}", {"headBlockHash": h, "safeBlockHash": h, "finalizedBlockHash": "0x" + "0" * 64}, None, secret=chains.JWT)
            if r["payloadStatus"]["status"] != "VALID":
                raise Fail(f"payload {i + 1} as head: {r['payloadStatus']}")
    right = any(not p.get("validationError") and p.get("errorCode") is None for p in t["engineNewPayloads"])
    head, want = node.block()["hash"], t["lastblockhash"] if right else before        # other tests used this node
    if head != want:
        raise Fail(f"the head is {head}, expected {want}")
    return note


def group(ctype, name, files):
    """All tests of one folder, on one node for each genesis."""
    tests, done = collections.OrderedDict(), 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for k, t in json.load(fh).items():
                if "engineNewPayloads" in t:
                    tests.setdefault((t["genesisBlockHeader"]["hash"], json.dumps(t["config"], sort_keys=True), t["network"]), []).append((k, t))
    end = time.time() + SECONDS                    # from here: big files take long to read
    total, bad, notes, passed = sum(map(len, tests.values())), [], [], 0
    log = suite.start_test(f"{name} ({ctype.name})", "", name, "blocktest")
    from simlib import Group, grade
    try:
        for (ghash, _, network), cases in tests.items():
            if SECONDS and done and time.time() > end:
                break
            files_, env = genesis(cases[0][1])
            node = Group(suite, log).start(ctype, {"/genesis.json": files_, **chains.JWT_FILE}, env)
            try:
                mine = node.block(0)["hash"]
                for k, t in cases:
                    if SECONDS and done and time.time() > end:
                        break
                    done += 1
                    try:
                        if mine != ghash:
                            raise Unclear(f"the genesis is {mine}, the test has {ghash}: is {network} known to the client?")
                        note = play(node, t)
                        passed += 1
                        notes += [f"{k}: {note}"] if note else []
                    except Exception as e:
                        bad.append((grade(e)[0], f"{k}: {e}"))
            finally:
                node.stop()
        text = f"{passed} of {done} tests passed; {done} of {total} tests in this folder ran, on {len(tests)} different genesis blocks" + (f" (stopped after {SECONDS:g}s)" if done < total else "")
        if bad:
            worst = "FAIL" if any(s == "FAIL" for s, _ in bad) else bad[0][0]
            suite.end_test(log, worst, text + "\n" + "\n".join(b for _, b in bad[:25]))
        else:
            text += f"\n{len(notes)} refused for a reason that neo did not expect:\n" + "\n".join(notes[:10]) if notes else ""
            suite.end_test(log, "PASS" if done else "UNCLEAR", text if done else "no test ran")
    except Exception as e:
        suite.end_test(log, *grade(e))


with sim.suite("blocktest", "Official block tests through the Engine API.") as suite:
    for c in sim.clients("engine", "launch"):
        if not ROOT:
            suite.end_test(suite.start_test(f"block tests ({c.name})", "", "block tests"), "NOT TESTED", "give --fixtures, where `neo fixtures VERSION --only blockchain_tests_engine/...` prints the folder")
            continue
        jobs = [(n, f) for n, f in folders().items() if sim.wanted("blocktest", n)]
        sim.each(jobs, lambda j: group(c, *j))
