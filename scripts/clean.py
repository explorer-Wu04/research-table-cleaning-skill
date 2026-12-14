"""Auditable transcription cleaning for long-form aggregate tables. Python 3.9+."""
import argparse
import csv
import hashlib
import io
import json
import platform
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D, Inexact, localcontext
from fractions import Fraction
from pathlib import Path

VERSION = "1.0.0"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def decode(s):
    return json.loads(s, object_pairs_hook=unique, parse_float=str, parse_int=str,
                      parse_constant=lambda x: require(False, "nonfinite JSON: " + x))


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def read_rows(data, cfg):
    text = data.decode(cfg.get("encoding", "utf-8-sig"), "strict")
    require(text.strip() and "\0" not in text and "\ufffd" not in text, "empty or damaged text")
    fmt = cfg.get("format", "csv")
    if fmt in ("json", "jsonl"):
        rows = decode(text) if fmt == "json" else [decode(x) for x in text.splitlines() if x.strip()]
        require(isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows),
                "need nonempty list of records")
        header = list(rows[0])
        require(all(r.keys() == rows[0].keys() for r in rows), "inconsistent JSON fields")
        require(all(x is None or isinstance(x, str) for r in rows for x in r.values()),
                "adapt nested or boolean fields first")
    else:
        require(fmt in ("csv", "tsv"), "unsupported format")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True,
                            delimiter=cfg.get("delimiter", "\t" if fmt == "tsv" else ","))
        header = next(reader)
        rows = []
        for i, row in enumerate(reader, 1):
            require(len(row) == len(header), f"ragged record {i}")
            rows.append(dict(zip(header, row)))
    require(header and len(set(header)) == len(header) and all(k.strip() for k in header),
            "blank or duplicate header")
    require(rows, "header only")
    return header, rows


def normalized(raw, spec):
    s = "" if raw is None else str(raw)
    for op in spec.get("ops", []):
        if op == "trim":
            s = s.strip()
        elif op == "casefold":
            s = s.casefold()
        elif op == "space":
            s = " ".join(s.split())
        elif op == "nfkc":
            s = unicodedata.normalize("NFKC", s)
        elif op == "minus":
            s = s.replace("−", "-")
        else:
            raise ValueError("unknown normalization " + op)
    return spec.get("map", {}).get(s, s) if s.strip() else s


def validate(c, header):
    require(c.get("source") and c.get("metrics") and c.get("key"), "source, metrics and key required")
    m, v, u = [c[k] for k in ("metric", "value", "unit")]
    require(len({m, v, u}) == 3 and m in c["key"] and not {v, u}.intersection(c["key"]),
            "key must include metric and exclude measurement and raw unit")
    require(len(c["key"]) == len(set(c["key"])), "repeated key field")
    needed = set(c["key"]) | set(c.get("fields", {})) | {v, u} | set(c.get("compare", []))
    require(needed <= set(header), f"unmapped fields {sorted(needed - set(header))}")
    require(c.get("conflict", "review") in ("review", "unique_valid"), "bad conflict mode")
    for field, f in c.get("fields", {}).items():
        require(set(f) <= {"ops", "map", "missing", "allowed", "required", "date"},
                "unknown field rule " + field)
        if field in (v, u):
            require(set(f) <= {"ops", "map"}, "put value missing and unit rules under metrics")
        require(all(isinstance(x, str) for x in f.get("map", {}).values()), "map to strings only")
    for name, spec in c["metrics"].items():
        require(set(spec) <= {"ref", "target", "units", "decimal", "bounds", "warn", "missing"},
                "unknown metric rule " + name)
        require(name and spec.get("ref") and spec["target"] and spec["units"], "incomplete rule " + name)
        require(spec.get("decimal", ".") in (".", ","), "bad decimal")
        for factor in spec["units"].values():
            a, b = factor if isinstance(factor, list) else (factor, "0")
            require(D(a).is_finite() and D(a) != 0 and D(b).is_finite(), "bad conversion")
        for kind in ("bounds", "warn"):
            lo, hi = spec.get(kind, [None, None])
            require(all(x is None or D(x).is_finite() for x in (lo, hi)), "bad range")
            require(lo is None or hi is None or D(lo) <= D(hi), "inverted range")


def outside(x, bounds):
    lo, hi = bounds
    return (lo is not None and x < D(lo)) or (hi is not None and x > D(hi))


def measure(e, c):
    row = e["normalized"]
    metric, value, unit = [row[c[k]] for k in ("metric", "value", "unit")]
    s = c["metrics"].get(metric)
    flags = e["flags"]
    if s:
        e.update(rule=s["ref"], target=s["target"])
        units = s["units"]
        if not unit.strip() or unit not in units:
            flags.append("unknown_unit")
    else:
        flags.append("unknown_metric")
    missing = {**c.get("missing", {}), **(s or {}).get("missing", {})}
    if value in missing or not value.strip():
        e["missing"] = missing.get(value, "blank")
        flags.append("missing")
        return
    if not s:
        return
    if re.match(r"^(?:[<>≤≥]|[~≈])", value):
        flags.append("qualified_value")
        return
    if s.get("decimal") == ",":
        if "." in value:
            flags.append("ambiguous_separator")
            return
        value = value.replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
        flags.append("invalid_number")
        return
    if not unit.strip() or unit not in units:
        return
    factor = units[unit]
    a, b = factor if isinstance(factor, list) else (factor, "0")
    with localcontext() as ctx:
        ctx.prec = 128
        ctx.traps[Inexact] = True
        x = D(value) * D(a)
        if D(b):
            x += D(b)
    e.update(formula=[a, b], candidate=str(x))
    if unit != s["target"] or D(a) != 1 or D(b):
        e["converted"] = True
        e["changes"][c["unit"]] = s["target"]
    if str(x) != row[c["value"]]:
        e["changes"][c["value"]] = str(x)
    if outside(x, s.get("bounds", [None, None])):
        flags.append("outside_bounds")
        return
    if outside(x, s.get("warn", [None, None])):
        flags.append("review_range")
    e["value"] = str(x)


def process(rows, cfg):
    ledger, groups = [], defaultdict(list)
    for i, raw in enumerate(rows, 1):
        norm, flags, edits = {}, [], {}
        for field, v in raw.items():
            spec = cfg.get("fields", {}).get(field, {})
            s = normalized(v, spec)
            if field not in (cfg["value"], cfg["unit"]) and (
                    not s.strip() or s in spec.get("missing", [])):
                if spec or field in cfg["key"]:
                    s = ""
                if field in cfg["key"] or spec.get("required"):
                    flags.append("missing:" + field)
            elif spec.get("date") and s:
                try:
                    s = datetime.strptime(s, spec["date"]).isoformat()
                except ValueError:
                    flags.append("bad_date:" + field)
            if spec.get("allowed") and s and s not in spec["allowed"]:
                flags.append("unknown:" + field)
            norm[field] = s
            if s != v:
                edits[field] = s
        key = [norm[f] for f in cfg["key"]]
        event = dict(record=i, raw=raw, normalized=norm, key=key, changes=edits, flags=flags,
                     rule=None, target=None, candidate=None, value=None, missing=None,
                     group=None, winner=None, action="quarantine")
        ledger.append(event)
        measure(event, cfg)
        bad_key = any(":" in f and f.split(":", 1)[1] in cfg["key"] for f in flags)
        if not bad_key and "unknown_metric" not in flags:
            groups[tuple(key)].append(event)
        if any(":" in f for f in flags):
            event["value"] = None

    for group in groups.values():
        valid = [e for e in group if e["value"] is not None]
        if len(group) == 1:
            if valid:
                valid[0].update(action="keep", winner=valid[0]["record"])
            continue
        values = {D(e["value"]) for e in valid}
        context = {tuple(e["normalized"][k] for k in cfg.get("compare", [])) for e in group}
        agree = len(context) == 1 and len(values) == 1
        resolve = agree and (len(valid) == len(group) or cfg.get("conflict") == "unique_valid")
        winner = valid[0] if resolve else None
        for e in group:
            e["group"] = group[0]["record"]
            if winner:
                e["winner"] = winner["record"]
                if e is winner:
                    e["action"] = "keep"
                elif e["value"] is not None:
                    e["action"] = "duplicate"
                else:
                    e["flags"].append("superseded_invalid")
            else:
                e["flags"].append("conflict" if valid else "no_valid_in_group")
    return ledger


def summary(events, c):
    def counts(items):
        return dict(sorted(Counter(items).items()))

    kept = [e for e in events if e["action"] == "keep"]
    report = dict(input=len(events), clean=len(kept), actions=counts(e["action"] for e in events),
                  flags=counts(f for e in events for f in e["flags"]),
                  missing=counts(e["missing"] for e in events if e["missing"] is not None),
                  duplicate_groups=len({e["group"] for e in events if e["group"] is not None}),
                  group_rows=sum(e["group"] is not None for e in events),
                  conversions=sum(e.get("converted", False) for e in events),
                  fields={}, metrics={})
    for k in events[0]["raw"]:
        n = sum((e["missing"] is not None if k == c["value"] else not e["normalized"][k].strip())
                for e in events)
        n_after = sum(not e["normalized"][k].strip() for e in kept)
        report["fields"][k] = dict(missing=n, fraction=[n, len(events)],
                                   clean_missing=n_after, clean_fraction=[n_after, len(kept)] if kept else None,
                                   edited=sum(k in e["changes"] for e in events),
                                   issues=counts(f for e in events for f in e["flags"]
                                                 if f.endswith(":" + k) or
                                                 (f == "unknown_unit" and k == c["unit"]) or
                                                 (f == "unknown_metric" and k == c["metric"]) or
                                                 (k == c["value"] and f in (
                                                     "outside_bounds", "invalid_number", "qualified_value",
                                                     "ambiguous_separator", "review_range", "missing"))))
    by_metric = defaultdict(list)
    for e in events:
        by_metric[e["normalized"][c["metric"]]].append(e)
    for k, group in by_metric.items():
        report["metrics"][k] = dict(input=len(group), actions=counts(e["action"] for e in group),
                                    flags=counts(f for e in group for f in e["flags"]),
                                    zero_kept=sum(e["action"] == "keep" and D(e["value"]) == 0 for e in group))
    return report



def csvdata(header, rows):
    f = io.StringIO(newline="")
    w = csv.DictWriter(f, fieldnames=header)
    w.writeheader()
    w.writerows(rows)
    return f.getvalue().encode("utf-8")


def outputs(data, rules):
    c = decode(rules.decode("utf-8-sig"))
    header, rows = read_rows(data, c)
    validate(c, header)
    ledger = process(rows, c)
    kept, review = [], []
    require(not set(header).intersection({"_record", "_action", "_flags", "_winner"}), "reserved header")
    for e in ledger:
        if e["action"] == "keep":
            row = dict(e["normalized"])
            row[c["value"]], row[c["unit"]] = e["value"], e["target"]
            kept.append(dict(row, _record=e["record"]))
        else:
            review.append(dict(e["raw"], _record=e["record"], _action=e["action"],
                               _flags="|".join(e["flags"]), _winner=e["winner"]))
    return {
        "clean.csv": csvdata(header + ["_record"], kept),
        "excluded.csv": csvdata(header + ["_record", "_action", "_flags", "_winner"], review),
        "audit.jsonl": "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ledger).encode(),
        "quality.json": dump(summary(ledger, c)).encode(),
    }


def verify(folder):
    def get(name):
        return (folder / name).read_bytes()

    meta = json.loads(get("run.json"))
    for k, sha in meta["sha256"].items():
        require(digest(get(k)) == sha, "hash mismatch: " + k)
    require(get("clean.py") == Path(__file__).read_bytes(), "use saved clean.py to replay")
    data = get("raw.bin")
    rules = get("rules.json")
    cfg = decode(rules.decode("utf-8-sig"))
    expected = outputs(data, rules)
    for k, content in expected.items():
        require(content == get(k), "replay mismatch: " + k)
    audit = [json.loads(line) for line in get("audit.jsonl").splitlines()]
    q = json.loads(get("quality.json"))
    source = read_rows(data, cfg)[1]
    seen, keys = set(), set()
    for name in ("clean.csv", "excluded.csv"):
        with (folder / name).open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                i = int(row["_record"])
                require(1 <= i <= len(source) and i not in seen, "invalid record partition")
                seen.add(i)
                e = audit[i - 1]
                require(e["record"] == i and e["raw"] == source[i - 1], "source mismatch")
                if name == "clean.csv":
                    key = tuple(row[k] for k in cfg["key"])
                    require(all(key) and key not in keys and list(key) == e["key"], "bad clean key")
                    keys.add(key)
                    require(e["action"] == "keep" and row[cfg["value"]] == e["value"]
                            and row[cfg["unit"]] == e["target"], "clean mismatch")
                else:
                    require(row["_action"] == e["action"] != "keep", "wrong partition")
                    if e["action"] == "duplicate":
                        win = audit[e["winner"] - 1]
                        require(win["action"] == "keep" and win["key"] == e["key"]
                                and D(win["value"]) == D(e["value"]), "invalid duplicate")
                if "formula" in e:
                    a, b = map(Fraction, e["formula"])
                    token = e["normalized"][cfg["value"]].replace(",", ".")
                    require((Fraction(e["candidate"]) - b) / a == Fraction(token),
                            f"unit reversal failed: {i}")
    require(len(seen) == len(audit) == len(source) == q["input"] == sum(q["actions"].values()),
            "rows lost")
    require(len(keys) == q["clean"] and summary(audit, cfg) == q, "report mismatch")
    return {k: q[k] for k in ("input", "clean", "actions", "flags", "duplicate_groups")}


def run(src, config, folder):
    require(not folder.exists(), "choose a new output directory")
    data, rules = src.read_bytes(), config.read_bytes()
    files = outputs(data, rules)
    files.update({"raw.bin": data, "rules.json": rules, "clean.py": Path(__file__).read_bytes()})
    metadata = dict(version=VERSION, python=platform.python_version(), source=src.name,
                    seed=None, sha256={k: digest(v) for k, v in files.items()})
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "result"
        stage.mkdir()
        for k, content in files.items():
            (stage / k).write_bytes(content)
        (stage / "run.json").write_bytes(dump(metadata).encode())
        result = verify(stage)
        stage.rename(folder)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    try:
        if args.verify and not args.paths:
            status = verify(args.verify)
        elif len(args.paths) == 3 and not args.verify:
            status = run(*args.paths)
        else:
            parser.error("INPUT RULES OUTDIR or --verify OUTDIR")
        print(dump({"verification": "pass", **status}))
    except Exception as exc:
        print(json.dumps(dict(status="failed", error=type(exc).__name__, detail=str(exc))), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

