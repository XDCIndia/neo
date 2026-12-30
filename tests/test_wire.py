"""simlib.rlpx and simlib.wire: published vectors, and a peer that talks to itself."""
import os, socket, sys, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from simlib import Fail, eth, rlpx, wire, xdpos


class Wire(unittest.TestCase):
    def test_aes(self):                       # FIPS 197, appendix C
        data = bytes.fromhex("00112233445566778899aabbccddeeff")
        self.assertEqual(rlpx.AES(bytes(range(16))).block(data).hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(rlpx.AES(bytes(range(32))).block(data).hex(), "8ea2b7ca516745bfeafc49904b496089")
        a, b = rlpx.CTR(bytes(16)), rlpx.CTR(bytes(16))
        self.assertEqual(a(b"x" * 5) + a(b"x" * 40), b(b"x" * 45))

    def test_running_hash(self):
        h, data = rlpx.Hash(), os.urandom(700)
        for n in (0, 1, 134, 135, 136, 137, 157):
            h.update(data[:n])
            data = data[n:] + data[:n]
            h2 = h.digest()
            self.assertEqual(h2, h.digest())
        self.assertEqual(rlpx.Hash(b"a" * 300).digest(), eth.keccak(b"a" * 300))

    def test_snappy(self):
        for n in (0, 1, 60, 65536, 70000):
            self.assertEqual(rlpx.decompress(rlpx.compress(b"ab" * n)), b"ab" * n)
        # "Wikipedia is a free, ..." style sample with copies: literal "abcd", then 8 bytes from 4 back
        self.assertEqual(rlpx.decompress(bytes([12, 3 << 2]) + b"abcd" + bytes([4 << 2 | 1, 4])), b"abcdabcdabcd")
        for bad in (bytes([4, 0, 97]), bytes([4, 1, 9])):
            with self.assertRaises(ValueError):
                rlpx.decompress(bad)

    def pair(self, spoil=None):
        a, b = socket.socketpair()
        for s in (a, b):
            s.settimeout(20)
            self.addCleanup(s.close)
        left, right, bad = rlpx.Peer(a), rlpx.Peer(b), []

        def serve():
            try:
                right.answer()
                if spoil:
                    spoil(right)
                right.greet([("eth", 100)])
            except Exception as e:
                bad.append(e)
        t = threading.Thread(target=serve)
        t.start()
        try:
            left.start(eth._mul(right.key))
            left.greet([("eth", 100), ("eth", 63)])
        finally:
            t.join(30)
        self.assertEqual(bad, [])
        return left, right

    def test_two_peers(self):
        left, right = self.pair()
        self.assertEqual(left.hello, {"name": "neo", "caps": [("eth", 100)]})
        for size in (0, 1, 15, 16, 5000):
            left.send(16 + 0xE0, [b"z" * size])
            code, data = right.read()
            self.assertEqual((code, eth.unrlp(data)), (16 + 0xE0, [b"z" * size]))
        right.send(rlpx.PING, [])
        right.send(rlpx.DISCONNECT, [3])
        with self.assertRaises(rlpx.Closed) as e:
            left.read()
        self.assertEqual(e.exception.reason, 3)

    def test_a_spoiled_frame_is_seen(self):
        with self.assertRaises(ValueError):
            self.pair(spoil=lambda p: p.out.update(b"x"))

    def test_consensus_messages(self):
        key = eth.test_key("v")
        block = wire.info("0x" + "11" * 32, 7, 5)
        v = wire.vote(key, block, 0)
        self.assertEqual(eth.recover(eth.keccak(eth.rlp([block, 0])), v[1]), eth.address(key))
        t = wire.timeout(key, 9, 0)
        self.assertEqual(eth.recover(eth.keccak(eth.rlp([9, 0])), t[1]), eth.address(key))

    def test_forged_certificates_are_found(self):
        keys, bad = [eth.test_key(f"v{i}") for i in range(4)], eth.test_key("outsider")
        committee = [eth.address(k) for k in keys]

        def block(n, rnd, signers):
            qc = wire.quorum_cert(signers, wire.info("0x" + "22" * 32, rnd - 1, n - 1), 0)
            return {"number": hex(n), "extraData": "0x02" + eth.rlp([rnd, qc]).hex()}
        good = [block(5, 5, keys[:3]), block(6, 6, keys)]
        self.assertIn("honest", xdpos.honest(good, committee, 1000))
        for forged in (block(7, 7, keys[:2] + [bad]), block(7, 7, keys[:2]), block(7, 7, keys[:2] + keys[:1]), block(7, 5000, keys)):
            with self.assertRaises(Fail):
                xdpos.honest(good + [forged], committee, 1000)


if __name__ == "__main__":
    unittest.main()
