"""Rewrites /genesis.json before a client sees it.

Simulators send one geth-format genesis. Doing the translation here, instead of
with jq in every start script, keeps the client definitions small.
"""
import json

BLOCKS = {
    "HOMESTEAD": ["homesteadBlock"], "DAO_BLOCK": ["daoForkBlock"],
    "TANGERINE": ["eip150Block"], "SPURIOUS": ["eip155Block", "eip158Block"],
    "BYZANTIUM": ["byzantiumBlock"], "CONSTANTINOPLE": ["constantinopleBlock"],
    "PETERSBURG": ["petersburgBlock"], "ISTANBUL": ["istanbulBlock"],
    "MUIR_GLACIER": ["muirGlacierBlock"], "MUIRGLACIER": ["muirGlacierBlock"],
    "BERLIN": ["berlinBlock"], "LONDON": ["londonBlock"],
    "ARROW_GLACIER": ["arrowGlacierBlock"], "GRAY_GLACIER": ["grayGlacierBlock"],
}
# Fork: blob target, blob maximum and fee update fraction, where the fork has its own.
TIMES = {"SHANGHAI": None, "CANCUN": (3, 6, 3338477), "PRAGUE": (6, 9, 5007716), "OSAKA": (6, 9, 5007716),
         "BPO1": (10, 15, 8346193), "BPO2": (14, 21, 11684671), "AMSTERDAM": (14, 21, 11684671)}


def translate(raw, env, defaults=None):
    """Apply HIVE_* fork variables, then the client's own missing-field defaults."""
    g = json.loads(raw)
    cfg = dict(g.get("config") or {})
    if "HIVE_CHAIN_ID" in env:
        cfg["chainId"] = int(env["HIVE_CHAIN_ID"])
    for name, keys in BLOCKS.items():
        v = env.get("HIVE_FORK_" + name)
        if v:
            for k in keys:
                cfg[k] = int(v)
    if env.get("HIVE_FORK_DAO_BLOCK"):
        cfg["daoForkSupport"] = True
    schedule = {}
    for name, blob in TIMES.items():
        key, v = name.lower() + "Time", env.get(f"HIVE_{name}_TIMESTAMP")
        if v:
            cfg[key] = int(v)
        if blob and key in cfg:
            given = [env.get(f"HIVE_{name}_BLOB_{x}") for x in ("TARGET", "MAX", "BASE_FEE_UPDATE_FRACTION")]
            schedule[name.lower()] = {k: int(g or d) for k, g, d in zip(("target", "max", "baseFeeUpdateFraction"), given, blob)}
    if schedule and "blobSchedule" not in cfg:
        cfg["blobSchedule"] = schedule
    if env.get("HIVE_TERMINAL_TOTAL_DIFFICULTY"):
        cfg["terminalTotalDifficulty"] = int(env["HIVE_TERMINAL_TOTAL_DIFFICULTY"])
        cfg["terminalTotalDifficultyPassed"] = True
    if "XDPoS" not in cfg:                 # geth refuses a genesis without a terminal difficulty
        cfg.setdefault("terminalTotalDifficulty", 2**63 - 1)
        cfg["terminalTotalDifficultyPassed"] = True
    g["config"] = cfg
    for path, values in (defaults or {}).items():
        node = g
        for part in path.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict):       # only where the genesis already has the section
            for k, v in values.items():
                node.setdefault(k, v)
    return json.dumps(g).encode()
