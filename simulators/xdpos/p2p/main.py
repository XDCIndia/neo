"""A peer that lies. It speaks the real wire protocol to each client, first correctly, then not.

After every attack the node must still run, take a new peer, and see new final blocks. The keys of the
forged messages are not in the committee, so nothing that they sign may count.

Settings: seconds=60 (how long finality may take to move again), rounds=40 (broken messages for each kind).
"""
import os, random, socket, time

from simlib import Fail, NotTested, Simulation, Unclear, expect, num, wait_until
from simlib.eth import keccak, rlp, test_key
from simlib.network import Network
from simlib.rlpx import BASE, Closed, varint
from simlib.targets import mesh
from simlib.wire import SYNC_INFO, TIMEOUT, VOTE, Eth, info, quorum_cert, timeout, timeout_cert, vote
from simlib.xdpos import Certificate, committed, honest

sim = Simulation()
SECONDS, ROUNDS = sim.setting("seconds", 60), sim.setting("rounds", 40)
OUTSIDERS = [test_key(f"outsider {i}") for i in range(4)]
FAR = 100_000                         # rounds ahead: a node that believes the forgery jumps there


def newest(node):
    """The newest block with its certificate."""
    b = node.block()
    return b, Certificate(b)


def alive(node, before):
    """The node answers, final blocks go on, and an honest peer can still join."""
    if not wait_until(lambda: committed(node) > before, SECONDS):
        raise Fail(f"no new final block within {SECONDS}s after the attack: still {committed(node)}")
    join(node).close()


def join(node, change=None, tries=5):
    for i in range(tries):                      # it may still count the last connection
        try:
            return Eth.join(node.enode(), change)
        except Closed as e:
            if i == tries - 1:
                raise Fail(f"a correct peer is refused: {e}")
            time.sleep(1.5)


def dropped(peer, seconds=15):
    """How the other side ended the connection, or None if it did not."""
    end = time.time() + seconds
    try:
        while time.time() < end:
            peer.read(max(0.1, end - time.time()))
    except TimeoutError:
        pass
    except Closed as e:
        return str(e)
    return None


def handshake(node):
    with join(node) as p:
        s, genesis = p.status, node.block(0)
        expect("0x" + s["genesis"].hex() == genesis["hash"], f"Status has another genesis than the RPC: {s['genesis'].hex()}")
        expect(s["network"] == int(node.rpc("net_version")), f"Status says network {s['network']}, the RPC says {node.rpc('net_version')}")
        head = node.rpc("eth_getBlockByHash", "0x" + s["head"].hex(), False)
        expect(head, f"the head in Status is not a block that the RPC knows: 0x{s['head'].hex()}")
        return f"eth/{p.version}, head {num(head['number'])}, offers {', '.join(f'{n}/{v}' for n, v in p.hello['caps'])}"


def headers(node):
    top = min(node.head(), 20)
    with join(node) as p:
        got = p.headers(1, top)
        expect(len(got) == top, f"asked for {top} headers, got {len(got)}")
        for i, h in enumerate(got, 1):
            want = node.block(i)["hash"]
            expect("0x" + keccak(rlp(h)).hex() == want, f"header {i} from the peer has hash 0x{keccak(rlp(h)).hex()}, the RPC says {want}")
        expect(p.headers(10**9, 5) == [], "headers that nobody has: the answer is not empty")
    return f"headers 1 to {top} have the hashes that the RPC gives"


def refused(field, value):
    def check(node):
        before = committed(node)
        def change(s):
            s[field] = value
            return s
        with join(node, change) as p:
            why = dropped(p)
        expect(why, "the node keeps a peer of another chain")
        alive(node, before)
        return why
    return check


def broken(node):
    """Random bytes, cut-off lists and wrong types for each message of the protocol."""
    rnd, before, cuts, sent = random.Random(sim.seed), committed(node), 0, 0
    p, codes = join(node), [*range(1, 17), VOTE, TIMEOUT, SYNC_INFO, 0xE3, 0xE4, 0xE5]
    shapes = [lambda: os.urandom(rnd.randrange(1, 200)), lambda: b"", lambda: b"\xc0", lambda: rlp([]) * 3, lambda: rlp([[], [[]], b""]),
              lambda: b"\xf9\xff\xff" + os.urandom(20), lambda: rlp([2**256 - 1] * 5), lambda: b"\xbf" + b"\xff" * 8, lambda: rlp([[[[[b"x"]]]]] * 9)]
    end = time.time() + 60
    try:
        for i in range(ROUNDS * len(codes)):
            if time.time() > end:
                break
            try:
                p.tell(codes[i % len(codes)], shapes[rnd.randrange(len(shapes))]())
                p.read(0.02)
            except TimeoutError:
                pass
            except Closed:
                cuts += 1
                p = join(node, tries=20)
            sent += 1
    finally:
        p.close()
    alive(node, before)
    return f"{sent} broken messages, {cuts} times disconnected, still healthy"


def bomb(node):
    """Snappy that announces 2 GB, and a message with a code that does not exist."""
    before, why = committed(node), []
    for code, body in ((VOTE, varint(2**31 - 1) + b"\0a"), (VOTE, varint(17 * 2**20) + b"\0a"), (3000, b"\1\0\xc0")):
        with join(node, tries=20) as p:
            p.frame(rlp(BASE + code) + body)
            why.append(dropped(p))
    alive(node, before)
    expect(all(why), "the node keeps a peer that sent an impossible message")
    return "; ".join(why)


def half_open(node):
    """Connections that never finish the handshake must not keep honest peers out."""
    before, held = committed(node), []
    public, _, where = node.enode().split("//")[1].partition("@")
    host, port = where.split("?")[0].rsplit(":", 1)
    try:
        for i in range(60):
            try:
                s = socket.create_connection((host, int(port)), 5)
                s.sendall(os.urandom(rnd_size(i)))
                held.append(s)
            except OSError:
                break
        join(node, tries=20).close()
    finally:
        for s in held:
            s.close()
    alive(node, before)
    return f"{len(held)} unfinished connections, and an honest peer still got in"


def rnd_size(i):
    return (1, 2, 50, 400)[i % 4]


def no_outsider(node, first):
    top = node.head()
    return honest([node.block(n) for n in range(max(first, 2), top + 1)], net.committee, FAR // 2)


def forged(make):
    def check(node):
        before, first = committed(node), node.head()
        sent, cuts, p, end = 0, 0, join(node), time.time() + 12
        try:
            while time.time() < end:
                b, c = newest(node)
                for code, payload in make(b, c):
                    try:
                        p.tell(code, payload)
                        p.read(0.02)
                    except TimeoutError:
                        pass
                    except Closed:
                        cuts += 1
                        p = join(node, tries=20)
                    sent += 1
        finally:
            p.close()
        if not sent:
            raise Unclear("nothing was sent")
        alive(node, before)
        return f"{sent} forged messages, {cuts} times disconnected; " + no_outsider(node, first)
    return check


def votes(b, c):
    n, rnd = num(b["number"]), c.block_round
    fake = "0x" + os.urandom(32).hex()
    for k in OUTSIDERS:
        yield VOTE, vote(k, info(b["hash"], rnd, n), c.gap)         # for the real block
        yield VOTE, vote(k, info(fake, rnd + 1, n + 1), c.gap)      # for a block that does not exist


def timeouts(b, c):
    for k in OUTSIDERS:
        for ahead in (0, 1, FAR):
            yield TIMEOUT, timeout(k, c.block_round + ahead, c.gap)


def certificates(b, c):
    rnd, n = c.block_round, num(b["number"])
    true = [info(c.hash, c.round, c.number), c.signatures, c.gap]
    block = info("0x" + os.urandom(32).hex(), rnd + FAR, n + 1)
    none = [0, [], 0]
    yield SYNC_INFO, [quorum_cert(OUTSIDERS, block, c.gap), none]
    yield SYNC_INFO, [quorum_cert(OUTSIDERS, info(b["hash"], rnd + FAR, n), c.gap), none]     # a real block: only the signatures are wrong
    yield SYNC_INFO, [quorum_cert(OUTSIDERS, info(b["hash"], rnd, n), c.gap), none]
    yield SYNC_INFO, [[block, c.signatures, c.gap], none]            # true signatures under another block
    yield SYNC_INFO, [[block, [], c.gap], none]                      # no signatures at all
    yield SYNC_INFO, [true, timeout_cert(OUTSIDERS, rnd + FAR, c.gap)]
    yield SYNC_INFO, [true, [rnd + FAR, [], c.gap]]


CHECKS = [("handshake", handshake, "protocol"), ("serves headers", headers, "protocol"),
          ("refuses another network id", refused(1, 999999), "protocol"), ("refuses another genesis", refused(4, b"\x11" * 32), "protocol"),
          ("broken messages", broken, "attack"), ("impossible sizes and codes", bomb, "attack"), ("unfinished handshakes", half_open, "attack"),
          ("forged votes", forged(votes), "forgery"), ("forged timeouts", forged(timeouts), "forgery"),
          ("forged certificates", forged(certificates), "forgery")]

with sim.suite("xdpos-p2p", "A peer that lies to each client of a private XDPoS network.") as suite:
    if sim.clients("xdpos", "launch"):
        with suite.group("network launch") as g:
            net = Network(sim, g, 20297)
            nodes = net.vals + net.follow
            mesh(nodes)
            if not wait_until(lambda: all(committed(n) >= 3 for n in nodes), 120):
                raise NotTested(f"the network does not finalise: {[committed(n) for n in nodes]}")
            seen = set()
            for node in nodes:
                if node.name in seen:
                    continue
                seen.add(node.name)
                for name, fn, kind in CHECKS:
                    suite.check(node, name, lambda: fn(node), kind)
            tops = {n.block(min(committed(x) for x in nodes))["hash"] for n in nodes}
            suite.check(nodes, "all nodes agree afterwards", lambda: expect(len(tops) == 1, f"different final blocks: {tops}"), "forgery")
