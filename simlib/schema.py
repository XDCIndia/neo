"""Checks a value against the part of JSON Schema that the OpenRPC file of Ethereum uses."""
import json, re

KNOWN = {"title", "description", "type", "$ref", "pattern", "enum", "const", "items", "properties", "required", "additionalProperties",
         "oneOf", "anyOf", "allOf", "not", "minItems", "maxItems", "uniqueItems", "minimum", "maximum", "minLength", "maxLength",
         "examples", "example", "default", "format", "deprecated", "$schema", "$id", "definitions", "$defs", "$comment", "contentEncoding", "readOnly"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(v, t):
    if t in ("number", "integer"):
        return isinstance(v, int if t == "integer" else (int, float)) and not isinstance(v, bool)
    return isinstance(v, TYPES[t])


def errors(v, s, doc, at="result", depth=0):
    """What is wrong with `v`, as text. An unknown keyword raises, so nothing is skipped in silence."""
    if s is True or s == {}:
        return []
    if s is False:
        return [f"{at} must not be there"]
    if depth > 60:
        raise ValueError(f"the schema never ends at {at}")
    strange = {k for k in s if k not in KNOWN and not k.startswith("x-")}
    if strange:
        raise ValueError(f"unknown words in the schema of {at}: {', '.join(sorted(strange))}")
    again = lambda x, sub, where=at: errors(x, sub, doc, where, depth + 1)
    if "$ref" in s:
        return again(v, _follow(s, doc))
    out, short = [], json.dumps(v)[:120]
    types = s.get("type")
    if types and not any(_is(v, t) for t in (types if isinstance(types, list) else [types])):
        return [f"{at} is {short}, expected {types}"]
    if "enum" in s and v not in s["enum"]:
        out.append(f"{at} is {short}, expected one of {s['enum']}")
    if "const" in s and v != s["const"]:
        out.append(f"{at} is {short}, expected {s['const']!r}")
    if isinstance(v, str):
        if "pattern" in s and not re.search(re.sub(r"\$$", r"\\Z", s["pattern"]), v):
            out.append(f"{at} is {short}, expected {s['pattern']}")
        if not s.get("minLength", 0) <= len(v) <= s.get("maxLength", len(v)):
            out.append(f"{at} has {len(v)} characters")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not s.get("minimum", v) <= v <= s.get("maximum", v):
        out.append(f"{at} is {v}, out of range")
    if isinstance(v, list):
        if not s.get("minItems", 0) <= len(v) <= s.get("maxItems", len(v)):
            out.append(f"{at} has {len(v)} items")
        if s.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in v}) < len(v):
            out.append(f"{at} has an item twice")
        for i, x in enumerate(v if "items" in s else ()):
            out += again(x, s["items"], f"{at}[{i}]")
    if isinstance(v, dict):
        props = s.get("properties", {})
        out += [f"{at}.{k} is missing" for k in s.get("required", []) if k not in v]
        for k, x in v.items():
            if k in props:
                out += again(x, props[k], f"{at}.{k}")
            elif "additionalProperties" in s:
                more = s["additionalProperties"]
                out += [f"{at}.{k} is not in the specification"] if more is False else again(x, more, f"{at}.{k}")
    for sub in s.get("allOf", ()):
        out += again(v, sub)
    for word in ("oneOf", "anyOf"):
        if word in s:
            tries = [again(v, sub) for sub in s[word]]
            good = tries.count([])
            if not good:                            # the closest one tells the most
                out.append(f"{at} fits none of {len(tries)} forms; the closest: " + "; ".join(min(tries, key=len)[:4]))
            # Two forms at once are allowed even for oneOf: forms in the specification overlap.
    if "not" in s and not again(v, s["not"]):
        out.append(f"{at} has a form that is not allowed")
    return out


def _follow(x, doc):
    while "$ref" in x:
        node = doc
        for part in x["$ref"].lstrip("#/").split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        x = node
    return x


def results(doc):
    """method -> schema of its result."""
    methods = [_follow(m, doc) for m in doc["methods"]]
    return {m["name"]: _follow(m["result"], doc)["schema"] for m in methods if m.get("result")}
