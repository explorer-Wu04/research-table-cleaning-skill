"""Inspect mounted G04 inputs; finalize only an existing, audited pair of files."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zlib


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def check(test, message):
    if not test:
        raise ValueError(message)


def contract(case):
    expected = case["output_contract"]
    check(set(expected) == {"figure", "labels_check"}, "Different contract: follow case.json manually")
    out = {"case_id": case["case_id"]}
    for k, spec in expected.items():
        name = spec["value"]
        check(spec["type"] == "path" and Path(name).name == name and name not in ("", ".", ".."),
              "Inspect output path contract manually")
        out[k] = name
    check(len({out["figure"], out["labels_check"], "result.json"}) == 3, "path collision")
    return out


def png(path):
    data = path.read_bytes()
    check(data.startswith(b"\x89PNG\r\n\x1a\n"), "not a PNG")
    i, pixels, size = 8, 0, None
    while i < len(data):
        n, kind = struct.unpack_from(">I4s", data, i)
        j = i + 8 + n
        check(j + 4 <= len(data) and zlib.crc32(data[i+4:j]) == struct.unpack_from(">I", data, j)[0],
              "broken PNG chunk")
        if kind == b"IHDR":
            size = struct.unpack_from(">II", data, i+8)
        if kind == b"IDAT":
            pixels += n
        i = j + 4
        if kind == b"IEND":
            check(size and all(size) and pixels and i == len(data), "incomplete PNG")
            try:
                from PIL import Image
            except ImportError:
                print("PNG chunk checks only; verify visual decoding separately")
            else:
                with Image.open(path) as im:
                    im.load()
            return size
    raise ValueError("missing PNG end")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["inspect", "finish"])
    p.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p.add_argument("--root", type=Path, help="local tests only")
    a = p.parse_args()
    c = read(a.case)
    out = contract(c)
    print(json.dumps(out, ensure_ascii=False))
    root = a.root or Path(c["output_root"])
    source = None
    for spec in c["input_files"]:
        f = a.case.parent / Path(spec["path"]).name if a.root else Path(spec["path"])
        data = f.read_bytes()
        check(len(data) == spec["bytes"] and hashlib.sha256(data).hexdigest() == spec["sha256"],
              f"Input mismatch: {f}. Inspect mounted version before proceeding.")
        print(f, len(data))
        if f.name == "original.png":
            source = data
        elif a.mode == "inspect" and f.suffix in (".md", ".json"):
            print(data.decode("utf-8-sig"))
    if a.mode == "inspect":
        return
    fig, labels = (root / out[k] for k in ("figure", "labels_check"))
    check(source and fig.read_bytes() != source, "missing source or unchanged file")
    print("PNG dimensions", png(fig))
    audit = read(labels)
    check(isinstance(audit, (dict, list)) and audit, "empty label report")
    if isinstance(audit, dict) and "case_id" in audit:
        check(audit["case_id"] == c["case_id"], "wrong audit case")
    result = root / "result.json"
    result.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check(read(result) == out, "metadata mismatch")
    print("Paths and basic structure verified. Label content requires independent review.")


if __name__ == "__main__":
    main()
