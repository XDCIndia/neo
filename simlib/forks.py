"""The chain config that belongs to the name of a fork in the official test files."""
import re

BLOCKS = ("homestead", "eip150", "eip155", "eip158", "byzantium", "constantinople", "petersburg", "istanbul", "berlin", "london")
TIMES = ("shanghai", "cancun", "prague", "osaka", "bpo1", "bpo2", "bpo3", "bpo4", "bpo5", "amsterdam")
HEADER = {"nonce": "nonce", "timestamp": "timestamp", "extraData": "extraData", "gasLimit": "gasLimit", "difficulty": "difficulty", "mixHash": "mixHash",
          "coinbase": "coinbase", "baseFeePerGas": "baseFeePerGas", "excessBlobGas": "excessBlobGas", "blobGasUsed": "blobGasUsed", "number": "number"}


def config(network, chain_id=1, schedule=None):
    """`network` is a fork, or a change such as CancunToPragueAtTime15k. Only forks from Paris on."""
    m = re.fullmatch(r"(\w+?)To(\w+)AtTime(\d+)(k?)", network)
    old, new, at = (m[1], m[2], int(m[3]) * (1000 if m[4] else 1)) if m else (network, None, 0)
    low = lambda n: "paris" if n.lower() == "merge" else n.lower()
    order = ("paris",) + TIMES
    for n in filter(None, (old, new)):
        if low(n) not in order:
            raise ValueError(f"no chain config for {network}")
    cfg = {"chainId": chain_id, "terminalTotalDifficulty": 0, "terminalTotalDifficultyPassed": True, "mergeNetsplitBlock": 0,
           "depositContractAddress": "0x00000000219ab540356cBB839Cbe05303d7705Fa"}
    cfg.update({f + "Block": 0 for f in BLOCKS})
    for f in order[1:order.index(low(old)) + 1]:
        cfg[f + "Time"] = 0
    if new:
        for f in order[order.index(low(old)) + 1:order.index(low(new)) + 1]:
            cfg[f + "Time"] = at
    blobs = {k.lower(): {"target": int(str(v["target"]), 0), "max": int(str(v["max"]), 0), "baseFeeUpdateFraction": int(str(v["baseFeeUpdateFraction"]), 0)}
             for k, v in (schedule or {}).items()}
    if blobs:
        cfg["blobSchedule"] = {k: v for k, v in blobs.items() if k + "Time" in cfg}
    return cfg


def genesis(test):
    """(genesis.json, environment) of one test of the kind blockchain_tests_engine."""
    c, h = test.get("config") or {}, test["genesisBlockHeader"]
    chain = int(str(c.get("chainid", c.get("chainId", 1))), 0)
    g = {"config": config(test["network"], chain, c.get("blobSchedule")), "alloc": test["pre"]}
    g.update({k: h[v] for k, v in HEADER.items() if v in h})
    return g, {"HIVE_NETWORK_ID": str(chain)}
