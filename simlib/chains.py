"""Test chains. The keys come from their names, so anybody can derive them: no value here."""
import gzip, json, os, time

from .eth import address, keccak, test_key, word

RICH = "0x" + "%x" % 10**27
JWT = b"secret" * 5 + b"se"       # the secret that hive's client definitions have built in
JWT_FILE = {"/jwt.hex": "0x" + JWT.hex()}
USER = test_key("user")

HISTORY = "0x0000f90827f1c53a10cb7a02335b175320002935"      # EIP-2935
BEACON_ROOTS = "0x000f3df6d732807ef1319fb7b8bb8522d0beac02"  # EIP-4788
CODE = {        # system contracts that Prague blocks need; EIP-7002 and EIP-7251 are the two in the middle
    HISTORY: "0x3373fffffffffffffffffffffffffffffffffffffffe14604657602036036042575f35600143038111604257611fff81430311604257611fff9006545f5260205ff35b5f5ffd5b5f35611fff60014303065500",
    "0x00000961ef480eb55e80d19ad83579a64c007002": "0x3373fffffffffffffffffffffffffffffffffffffffe1460cb5760115f54807fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff146101f457600182026001905f5b5f82111560685781019083028483029004916001019190604d565b909390049250505036603814608857366101f457346101f4575f5260205ff35b34106101f457600154600101600155600354806003026004013381556001015f35815560010160203590553360601b5f5260385f601437604c5fa0600101600355005b6003546002548082038060101160df575060105b5f5b8181146101835782810160030260040181604c02815460601b8152601401816001015481526020019060020154807fffffffffffffffffffffffffffffffff00000000000000000000000000000000168252906010019060401c908160381c81600701538160301c81600601538160281c81600501538160201c81600401538160181c81600301538160101c81600201538160081c81600101535360010160e1565b910180921461019557906002556101a0565b90505f6002555f6003555b5f54807fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff14156101cd57505f5b6001546002828201116101e25750505f6101e8565b01600290035b5f555f600155604c025ff35b5f5ffd",
    "0x0000bbddc7ce488642fb579f8b00f3a590007251": "0x3373fffffffffffffffffffffffffffffffffffffffe1460d35760115f54807fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff1461019a57600182026001905f5b5f82111560685781019083028483029004916001019190604d565b9093900492505050366060146088573661019a573461019a575f5260205ff35b341061019a57600154600101600155600354806004026004013381556001015f358155600101602035815560010160403590553360601b5f5260605f60143760745fa0600101600355005b6003546002548082038060021160e7575060025b5f5b8181146101295782810160040260040181607402815460601b815260140181600101548152602001816002015481526020019060030154905260010160e9565b910180921461013b5790600255610146565b90505f6002555f6003555b5f54807fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff141561017357505f5b6001546001828201116101885750505f61018e565b01600190035b5f555f6001556074025ff35b5f5ffd",
    BEACON_ROOTS: "0x3373fffffffffffffffffffffffffffffffffffffffe14604d57602036146024575f5ffd5b5f35801560495762001fff810690815414603c575f5ffd5b62001fff01545f5260205ff35b5f5ffd5b62001fff42064281555f359062001fff015500",
}


def ethereum_genesis(chain_id=20271, last="prague"):
    """Proof of stake from block 0, with every fork up to `last` active."""
    cfg = {"chainId": chain_id, "terminalTotalDifficulty": 0, "terminalTotalDifficultyPassed": True}
    for f in ("homestead", "eip150", "eip155", "eip158", "byzantium", "constantinople", "petersburg",
              "istanbul", "berlin", "london", "mergeNetsplit"):
        cfg[f + "Block"] = 0
    cfg["blobSchedule"] = {}
    for f, target, top, frac in (("shanghai", 0, 0, 0), ("cancun", 3, 6, 3338477), ("prague", 6, 9, 5007716), ("osaka", 6, 9, 5007716)):
        cfg[f + "Time"] = 0
        if target:
            cfg["blobSchedule"][f] = {"target": target, "max": top, "baseFeeUpdateFraction": frac}
        if f == last:
            break
    alloc = {address(USER): {"balance": RICH}}
    alloc.update({a: {"balance": "0x0", "nonce": "0x1", "code": c} for a, c in CODE.items()})
    return {"config": cfg, "alloc": alloc, "nonce": "0x0", "timestamp": "0x0", "extraData": "0x", "gasLimit": "0x1c9c380",
            "difficulty": "0x0", "mixHash": "0x" + "0" * 64,
            "coinbase": "0x" + "c0" * 20,      # not 0: calls to the block producer are cheaper, and random programs often call address 0
            "baseFeePerGas": "0x3b9aca00"}


def _validator_storage(base, validators):
    """What the 0x88 validator contract holds after these candidates staked for themselves."""
    st, stake = dict(base), 50_000 * 10**18
    key = lambda n: "0x" + word(n % 2**256).hex()
    put = lambda k, v: st.__setitem__(key(k), key(v))
    array = lambda slot: int.from_bytes(keccak(word(slot)), "big")
    entry = lambda a, slot: int.from_bytes(keccak(word(a) + word(slot)), "big")
    for slot in (7, 8, 9, 10):
        put(slot, len(validators))
    for i, a in enumerate(int(v, 16) for v in validators):
        put(array(7) + i, a)
        put(array(8) + i, a)
        state = entry(a, 1)
        put(state, (1 << 160) | a)
        put(state + 1, stake)
        put(entry(a, state + 2), stake)
        for slot in (2, 6):
            put(entry(a, slot), 1)
            put(array(entry(a, slot)), a)
    return st


def validator_keys(n=4):
    return [test_key(f"xdpos validator {i}") for i in range(n)]


def xdpos_genesis(keys, chain_id=20272, epoch=900, gap=450, period=2, switch=None, timeout=10, step=10, timestamp=None):
    """An XDPoS chain that starts on V1 and moves to V2 at `switch` (default: one epoch)."""
    with open(os.path.join(os.path.dirname(__file__), "xdpos-contracts.json"), encoding="utf-8") as f:
        alloc = json.load(f)["alloc"]
    switch = epoch if switch is None else switch
    who = sorted(address(k) for k in keys)
    contract = alloc["0" * 38 + "88"]
    contract["storage"] = _validator_storage(contract["storage"], who)
    contract["balance"] = hex(50_000 * 10**18 * len(who))
    for a in alloc.values():
        a.setdefault("balance", "0x0")
    for a in who + [address(USER)]:
        alloc[a[2:]] = {"balance": RICH}
    v2 = {"maxMasternodes": 108, "switchRound": 0, "minePeriod": period, "timeoutSyncThreshold": 3, "timeoutPeriod": timeout,
          "certificateThreshold": 0.667, "expTimeoutConfig": {"base": 0, "maxExponent": 0}}
    cfg = {"chainId": chain_id, "homesteadBlock": 1, "eip150Block": 2, "eip155Block": 3, "eip158Block": 3, "byzantiumBlock": 4,
           "XDPoS": {"period": period, "epoch": epoch, "reward": 5000, "rewardCheckpoint": epoch, "gap": gap,
                     "foudationWalletAddr": who[0], "SkipV1Validation": False,
                     "v2": {"SwitchEpoch": 0, "switchBlock": switch, "config": v2, "allConfigs": {"0": v2}}}}
    # XDC gates each change on its own block. They come in the order that XDC demands, the last three `step` blocks apart after the V2 switch.
    for k in ("constantinople", "petersburg", "istanbul", "berlin", "london", "merge", "shanghai", "tipSigning",
              "tipRandomize", "tipIncreaseMasternodes", "denylist", "tipNoHalvingMNReward", "tipXDCX", "tipXDCXLending",
              "tipXDCXCancellationFee", "tipTRC21Fee", "gas50x", "tipXDCXMinerDisable", "tipXDCXReceiverDisable"):
        cfg[k + "Block"] = 5
    cfg["tip2019Block"] = 1
    for i, k in enumerate(("eip1559", "cancun", "prague")):
        cfg[k + "Block"] = max(switch, 5) + step * (i + 1)
    # Without it, validators with different gas targets cannot take turns. XDC wants it at Cancun or later.
    cfg["dynamicGasLimitBlock"] = cfg["cancunBlock"]
    cfg.update(trc21IssuerSMC="0x8c0faeb5C6bEd2129b8674F262Fd45c4e9468bee", xdcxListingSMC="0xDE34dD0f536170993E8CFF639DdFfCF1A85D3E53",
               relayerRegistrationSMC="0x16c63b79f9C8784168103C0b74E6A59EC2de4a02",
               lendingRegistrationSMC="0x7d761afd7ff65a79e4173897594a194e3c506e57")
    zero = "0x" + "0" * 64
    return {"config": cfg, "alloc": alloc, "nonce": "0x0", "timestamp": hex(int(time.time()) - 5 if timestamp is None else timestamp), "gasLimit": "0x280de80",
            "extraData": "0x" + "00" * 32 + "".join(a[2:] for a in who) + "00" * 65, "difficulty": "0x1", "mixHash": zero,
            "coinbase": "0x" + "0" * 40, "number": "0x0", "gasUsed": "0x0", "parentHash": zero, "baseFeePerGas": None}


# The recorded V1 chain: blocks 1 to V1_LAST of this genesis, made by four XDC validators
# (tools/record_v1.py). XDC fixes the V1 epoch at 900 blocks, so playing them live takes 15 minutes.
V1_CHAIN, V1_START, V1_SWITCH = 20274, 1798500000, 900


def v1_genesis():
    return xdpos_genesis(validator_keys(), V1_CHAIN, period=1, switch=V1_SWITCH, step=2, timestamp=V1_START)


def v1_blocks():
    with gzip.open(os.path.join(os.path.dirname(__file__), "xdpos-v1-chain.rlp.gz")) as f:
        return f.read()
