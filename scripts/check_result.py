"""Check case identity, required top-level keys, types and deliverables offline."""
import argparse
import json
from pathlib import Path


def insist(condition, message):
    if not condition:
        raise ValueError(message)


def no_duplicates(pairs):
    obj = dict(pairs)
    insist(len(obj) == len(pairs), "duplicate key")
    return obj


def read(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_duplicates)
    json.dumps(obj, allow_nan=False)
    insist(isinstance(obj, dict), "object expected")
    return obj


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", type=Path)
    p.add_argument("result", type=Path)
    p.add_argument("--keys", nargs="+", default=[])
    p.add_argument("--files", nargs="+", default=[])
    a = p.parse_args()
    case, result = read(a.case), read(a.result)
    insist(case.get("case_id") not in (None, "") and result.get("case_id") == case["case_id"]
           and type(result["case_id"]) is type(case["case_id"]), "case_id mismatch")
    schema = case.get("output_contract")
    required = set(a.keys)
    props = {}
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        props = schema["properties"]
        required.update(schema.get("required", list(props)))
        if schema.get("additionalProperties") is False:
            insist(not set(result).difference(props), "unexpected field")
    elif isinstance(schema, list) and all(isinstance(x, str) for x in schema):
        required.update(schema)
    elif isinstance(schema, dict) and not a.keys:
        for k in ("required", "required_fields", "fields"):
            if isinstance(schema.get(k), list) and all(isinstance(x, str) for x in schema[k]):
                required.update(schema[k])
                break
        else:
            required.update(schema)
    insist(required, "pass --keys using the actual contract")
    insist(not required.difference(result), f"missing keys {sorted(required.difference(result))}")
    types = {"string": (str,), "number": (int, float), "integer": (int,), "boolean": (bool,),
             "object": (dict,), "array": (list,), "null": (type(None),)}
    for k, s in props.items():
        if k in result and isinstance(s, dict) and "type" in s:
            choices = s["type"] if isinstance(s["type"], list) else [s["type"]]
            insist(any(type(result[k]) in types[t] for t in choices), f"wrong type {k}")
    root = a.result.parent.resolve()
    for name in a.files:
        file = (root / name).resolve()
        insist(root in file.parents and file.is_file() and file.stat().st_size, f"bad artifact {name}")
    print(json.dumps(dict(checked=sorted(required), files=a.files,
                          inspect_empty=[k for k, v in result.items() if v in (None, "", [], {})])))


if __name__ == "__main__":
    main()
