"""Optional local compositor for permitted post-editing. All boxes are half-open pixels."""
import json
import sys
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageChops, ImageDraw, ImageFont


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rectangle(b, size):
    x, y, r, d = b
    require(all(type(v) is int for v in b) and 0 <= x < r <= size[0] and 0 <= y < d <= size[1],
            f"invalid bounds {b} for {size}")
    return tuple(b)


def intersects(b, c):
    return max(b[0], c[0]) < min(b[2], c[2]) and max(b[1], c[1]) < min(b[3], c[3])


@lru_cache(None)
def cmap(path, index):
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return None
    with TTFont(path, fontNumber=index, lazy=True) as face:
        return set(face.getBestCmap() or {})


def typograph(cfg, wh):
    # Each row must be an exact consecutive slice of a trusted string.
    groups = cfg["groups"]
    require(groups, "missing text groups")
    lines, checks = [], []
    for group in groups:
        text = group["text"]
        rows = group.get("lines", [text])
        require(text and "".join(rows) == text, f"character mismatch for {text!r}")
        path = group.get("font", cfg.get("font"))
        index = group.get("index", cfg.get("index", 0))
        require(path, "supply a font file")
        table = cmap(path, index)
        if table is not None:
            missing = {ch for ch in text if ord(ch) not in table}
            require(not missing, f"missing glyphs: {missing}")
        checks.append({"target": text, "rows": rows, "font": Path(path).name,
                       "index": index, "cmap_checked": table is not None})
        for row in rows:
            # A space at a wrapped English line end remains in the source reconstruction.
            require(row.strip() and "\n" not in row, "empty row or embedded newline")
            lines.append((row.strip(" "), path, index, group.get("ratio", 1),
                          group.get("color", cfg.get("color", "#202020"))))
    w, h = wh
    angle = cfg.get("angle", 0)
    require(angle in (0, 90, 180, 270), "right-angle rotation only")
    if angle in (90, 270):
        w, h = h, w
    align = {"left": 0, "center": .5, "right": 1}[cfg.get("align", "center")]
    for px in range(cfg["px"], cfg.get("min_px", cfg["px"]) - 1, -1):
        gap = cfg.get("gap", max(2, round(px * .24)))
        require(gap >= 0 and px > 0, "invalid font size or gap")
        blocks = []
        for s, path, index, ratio, color in lines:
            font = ImageFont.truetype(path, round(px * ratio), index=index)
            l, t, r, b = font.getbbox(s)
            require(r > l and b > t, f"zero ink for {s}")
            blocks.append((s, font, color, l, t, r-l, b-t))
        height = sum(b[-1] for b in blocks) + (len(lines)-1)*gap
        if height > h or max(b[-2] for b in blocks) > w:
            continue
        layer = Image.new("RGBA", (w, h))
        y = (h-height)//2
        draw = ImageDraw.Draw(layer)
        for s, font, color, left, top, width, high in blocks:
            x = round((w-width)*align)
            draw.text((x-left, y-top), s, font=font, fill=color)
            y += high+gap
        require(layer.getbbox(), "no visible glyphs")
        return layer.rotate(angle, expand=True), {"groups": checks, "px": px,
                "line_px": [b[1].size for b in blocks], "gap": gap, "angle": angle}
    raise ValueError("does not fit; adjust breaks or use verified free space within the same node")


def pixels(a, b):
    bands = ImageChops.difference(a, b).split()
    diff = bands[0]
    for band in bands[1:]:
        diff = ImageChops.lighter(diff, band)
    return diff.point([0]+[255]*255)


def compose(plan, dest):
    src = Image.open(plan["source"])
    base = src.convert("RGBA")
    result, size = base.copy(), base.size
    plate = None
    if "plate" in plan:
        plate = Image.open(plan["plate"]).convert("RGBA")
        require(plate.size == size, "plate must be registered to source")
    used = [(rectangle(b, size), "protected") for b in plan.get("protect", [])]
    allowed = Image.new("L", size)
    logs, ids = [], set()
    for entry in plan["edits"]:
        name, action = entry["id"], entry["action"]
        require(name and name not in ids, "duplicate or empty occurrence id")
        ids.add(name)
        require(action in ("replace", "delete", "model"), f"bad action {action}")
        require(entry["erase"], "supply old ink or model patch bounds")
        old = [rectangle(b, size) for b in entry["erase"]]
        regions = old.copy()
        if action == "replace":
            box = rectangle(entry["box"], size)
            regions.append(box)
        for reg in regions:
            for other, who in used:
                require(not intersects(reg, other), f"{name} overlaps {who}")
            allowed.paste(255, reg)
        used.extend((b, name) for b in regions)
        log = {"id": name, "action": action, "regions": regions}
        for b in old:
            if "fill" in entry:
                require(action != "model", "model patch requires plate")
                result.paste(entry["fill"], b)
            else:
                require(plate is not None, "need verified model plate or uniform fill")
                result.paste(plate.crop(b), b)
        if action == "replace":
            layer, layout = typograph({**plan.get("style", {}), **entry},
                                      (box[2]-box[0], box[3]-box[1]))
            result.alpha_composite(layer, box[:2])
            log.update(layout)
        logs.append(log)
    changed = pixels(base, result)
    require(changed.getbbox(), "no pixel changes")
    for log in logs:
        require(any(changed.crop(b).getbbox() for b in log["regions"]),
                f"unchanged occurrence {log['id']}")
    params = {k: src.info[k] for k in ("icc_profile", "dpi") if k in src.info}
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "candidate.png"
    require(out.resolve() != Path(plan["source"]).resolve(), "refuse to overwrite source")
    if src.mode == "RGB" and result.getchannel("A").getextrema() == (255,255):
        result = result.convert("RGB")
    result.save(out, **params)
    actual = Image.open(out).convert("RGBA")
    changed = pixels(base, actual)
    require(not ImageChops.subtract(changed, allowed).getbbox(), "change outside edit zones")
    changed.save(dest / "diff.png")
    report = {"size": size, "changed_pixels": changed.histogram()[255],
              "outside_regions": 0, "layout_only_not_visual_verification": logs}
    (dest / "layout.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")


if __name__ == "__main__":
    compose(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")), Path(sys.argv[2]))
