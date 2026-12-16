"""Offline SVG render proof, PNG comparison, ink checks and local edit probes."""
import argparse
import base64
import copy
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from compose import preview

try:
    from PIL import Image, ImageChops
except ImportError:
    raise SystemExit("Pillow missing: no render checks performed")


def tag(node):
    return node.tag.rsplit("}", 1)[-1]


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def document(path):
    """Render a parsed copy only. No remote/local files, scripts or active content."""
    raw = path.read_text("utf-8-sig")
    need(not re.search(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", raw, re.I), "use standalone SVG")
    root = ET.fromstring(raw)
    need(tag(root) == "svg", "missing SVG root")
    ids = [e.get("id") for e in root.iter() if "id" in e.attrib]
    need(len(set(ids)) == len(ids) and "" not in ids, "duplicate/empty id")
    for e in root.iter():
        name = tag(e).lower()
        need(name not in {"script", "foreignobject", "animate", "animatemotion", "animatetransform",
                          "set", "audio", "video", "iframe", "include"}, f"unsupported element {name}")
        css = ["".join(e.itertext())] if name == "style" else []
        for attr, value in e.items():
            key = attr.rsplit("}", 1)[-1].lower()
            need(key not in {"base", "src"} and not key.startswith("on"), f"unsupported {key}")
            if key == "href":
                if value.startswith("#") and value[1:] in ids:
                    continue
                m = re.fullmatch(r"data:image/(png|jpeg);base64,(.+)", value, re.I | re.S)
                need(name == "image" and m, f"nonlocal or unresolvable reference in {name}")
                data = base64.b64decode("".join(m[2].split()), validate=True)
                with Image.open(BytesIO(data), formats=[m[1].upper()]) as im:
                    im.load()
            elif key == "style" or "url" in value.lower() or "\\" in value or "/*" in value:
                css.append(value)
        for s in css:
            need(not re.search(r"@|\\|/\*|(?:image|image-set|src)\s*\(", s, re.I), "unsupported CSS")
            for fragment in re.findall(r"""url\s*\(\s*['"]?#([^'"\s)]+)['"]?\s*\)""", s, re.I):
                need(fragment in ids, "broken SVG paint reference")
            stripped = re.sub(r"""url\s*\(\s*['"]?#[^'"\s)]+['"]?\s*\)""", "", s, flags=re.I)
            need(not re.search(r"url\s*\(", stripped, re.I), "external CSS reference")
    return root


def diff(a, b):
    # Check composited colors and alpha, ignoring RGB under fully transparent pixels.
    need(a.size == b.size, f"dimensions differ: {a.size} vs {b.size}")
    mask = ImageChops.difference(a.getchannel("A"), b.getchannel("A"))
    for color in ("black", "white"):
        bg = Image.new("RGBA", a.size, color)
        d = ImageChops.difference(Image.alpha_composite(bg, a), Image.alpha_composite(bg, b))
        for c in d.split()[:3]:
            mask = ImageChops.lighter(mask, c)
    return mask


def pixels(mask):
    return sum(mask.histogram()[1:])


SUPPORT = {"defs", "style", "clipPath", "mask", "pattern", "marker", "filter", "symbol",
           "title", "desc", "metadata", "linearGradient", "radialGradient"}


def isolate(root, target):
    """Retain the inheritance and transform chain. Keep definitions and CSS in place."""
    parent = {child: p for p in root.iter() for child in p}
    while target is not root:
        p = parent[target]
        for index, e in enumerate(list(p)):
            if e is not target and tag(e) not in SUPPORT:
                # A visible sibling can also serve as the source of a <use>.
                # Hiding the source itself would accidentally hide its copies.
                defs = ET.Element("{http://www.w3.org/2000/svg}defs")
                defs.append(e)
                p[index] = defs
        target = p


def padded(root, w, h):
    """Grow a congruent viewport to detect ink beyond the canvas on absolute layouts."""
    x, y, vw, vh = map(float, root.get("viewBox", f"0 0 {w} {h}").replace(",", " ").split())
    need(vw > 0 and vh > 0, "invalid viewBox")
    if abs(vw / w - vh / h) > 1e-5 or any("%" in str(e.get(k, "")) for e in root.iter()
                                           for k in ("x", "y", "dx", "dy", "font-size")):
        return 0
    margin = max(16, min(120, int(max(w, h) * .1)))
    d = margin * vw / w
    root.set("viewBox", f"{x-d} {y-d} {vw+2*d} {vh+2*d}")
    root.set("width", str(w + 2 * margin))
    root.set("height", str(h + 2 * margin))
    return margin


def run(args, folder, report):
    root = document(args.svg)
    errors, warnings = report["errors"], report["warnings"]

    def render(doc, name="sample"):
        src, out = folder / "copy.svg", folder / (name + ".png")
        ET.ElementTree(doc).write(src, encoding="utf-8", xml_declaration=True)
        preview(src, out)
        with Image.open(out, formats=["PNG"]) as im:
            return im.convert("RGBA")

    original = render(root, "render")
    w, h = original.size
    report["size"] = [w, h]
    need(original.getchannel("A").getbbox() and any(lo != hi for lo, hi in original.getextrema()),
         "empty, fully transparent or uniform rendering")
    if args.png:
        with Image.open(args.png, formats=["PNG"]) as im:
            mask = diff(original, im.convert("RGBA"))
        count = pixels(mask)
        report["comparison"] = {"different_pixels": count, "max_delta": mask.getextrema()[1]}
        if count:
            mask.save(folder / "difference.png")
            errors.append(f"PNG differs from this render at {count} pixels; verify engine and freshness")

    marks = list(root.iter())
    ids = {e.get("id"): i for i, e in enumerate(marks) if e.get("id")}
    need(not set(args.probe) - ids.keys(), f"unknown probe IDs: {set(args.probe) - ids.keys()}")
    need(not set(args.avoid_text) - ids.keys(), "unknown --avoid-text ID")
    hidden_defs = {child for e in marks if tag(e) in SUPPORT for child in e.iter()}
    texts = [i for i, e in enumerate(marks) if tag(e) == "text" and e not in hidden_defs
             and "".join(e.itertext()).strip()]
    if len(texts) > args.limit:
        warnings.append(f"sampled {args.limit} of {len(texts)} text elements")
        texts = [texts[j * len(texts) // args.limit] for j in range(args.limit)]
    ink = []
    for i in texts:
        node = marks[i]
        name = node.get("id") or f"element[{i}]"
        isolated = copy.deepcopy(root)
        isolate(isolated, list(isolated.iter())[i])
        margin = padded(isolated, w, h)
        alpha = render(isolated).getchannel("A")
        bounds = alpha.getbbox()
        if not bounds:
            warnings.append(f"{name}: no isolated ink; check visibility/font/clip")
            continue
        x, y, r, b = box = [n - margin for n in bounds]
        report["ink_bounds"][name] = box
        if min(x, y, w-r, h-b) < 0:
            errors.append(f"{name}: ink outside canvas {box}")
        elif min(x, y, w-r, h-b) == 0:
            warnings.append(f"{name}: ink touches border; check cropping")
        if not margin:
            report["padding_skipped"] = True
        clipped = alpha.crop((margin, margin, w+margin, h+margin))
        bb = clipped.getbbox()
        if not bb:
            continue
        tile = clipped.crop(bb).point(lambda a: 255 if a >= 64 else 0)
        for prev, pb, other in ink:
            left, top = max(bb[0], pb[0]), max(bb[1], pb[1])
            right, bottom = min(bb[2], pb[2]), min(bb[3], pb[3])
            if left < right and top < bottom:
                def overlap(t, p):
                    return t.crop((left-p[0], top-p[1], right-p[0], bottom-p[1]))
                n = pixels(ImageChops.darker(overlap(tile, bb), overlap(other, pb)))
                if n:
                    serious = n >= max(3, .05 * min(pixels(tile), pixels(other)))
                    (errors if serious else warnings).append(f"{name} and {prev}: {n} shared ink pixels")
        ink.append((name, bb, tile))
    if report.get("padding_skipped"):
        warnings.append("relative layout or aspect mismatch: inspect clipped margins manually")

    for name in dict.fromkeys(args.avoid_text):
        i = ids[name]
        need(i and marks[i] not in hidden_defs and not any(tag(el) == "text" for el in marks[i].iter()),
             f"{name}: use a visible text-free icon or connector for --avoid-text")
        solo = copy.deepcopy(root)
        isolate(solo, list(solo.iter())[i])
        shape = render(solo).getchannel("A").point(lambda a: 255 if a >= 64 else 0)
        if not shape.getbbox():
            warnings.append(name + ": no isolated ink to test")
        for label, bb, tile in ink:
            n = pixels(ImageChops.darker(shape.crop(bb),tile))
            if n:
                (errors if n >= 3 else warnings).append(f"{label} crosses {name} at {n} pixels")
    for n, name in enumerate(dict.fromkeys(args.probe), 1):
        i = ids[name]
        need(i and marks[i] not in hidden_defs, f"{name}: probe a visible instance, not root/definition")
        # Derive a mask of permitted changes from this instance alone in both states.
        solo = copy.deepcopy(root)
        isolate(solo, list(solo.iter())[i])
        before = render(solo).getchannel("A")
        edited = copy.deepcopy(root)
        e = list(edited.iter())[i]
        kind = "move"
        if tag(e) == "text" and (e.text or "").strip():
            kind = "change first glyph"
            e.text = re.sub(r"\S", lambda m: "W" if m[0] != "W" else "i", e.text, count=1)
        else:
            e.set("transform", "translate(4 3) " + e.get("transform", ""))
        changed = diff(original, render(edited, f"edit-{n}"))
        isolate(edited, e)
        allowed = ImageChops.lighter(before, render(edited).getchannel("A"))
        outside = ImageChops.subtract(changed, allowed.point(lambda a: 255 if a else 0))
        report["probes"][name] = {"edit": kind, "changed": pixels(changed),
                                  "outside": pixels(outside), "bounds": changed.getbbox()}
        if not before.getbbox() or not changed.getbbox():
            errors.append(f"{name}: no isolated ink or no visible effect from {kind}")
        if outside.getbbox():
            errors.append(f"{name}: edit also changed other pixels; check shared references")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("svg", type=Path)
    parser.add_argument("--png", type=Path, help="preview from the same engine, at native scale")
    parser.add_argument("--work", type=Path, required=True, help="scratch directory outside delivery")
    parser.add_argument("--probe", nargs="+", action="extend", default=[], metavar="ID")
    parser.add_argument("--avoid-text", nargs="+", action="extend", default=[], metavar="ID",
                        help="selected text-free SVG objects that labels must not overlap")
    parser.add_argument("--limit", type=int, default=32, help="maximum isolated texts to check")
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("limit must be nonnegative")
    args.work.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="proof-", dir=args.work))
    report = dict(svg=args.svg.name, errors=[], warnings=[], ink_bounds={}, probes={})
    try:
        run(args, folder, report)
    except (ValueError, OSError, RuntimeError, ImportError, subprocess.SubprocessError,
            ET.ParseError, Image.DecompressionBombError, SyntaxError) as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    dest = folder / "report.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for key in ("errors", "warnings"):
        for issue in report[key]:
            print(key.upper(), issue)
    print(len(report["errors"]), "errors,", len(report["warnings"]), "warnings.", dest)
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
