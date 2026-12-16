"""Apply explicit, local edits to an existing SVG. No inferred replacements."""
import argparse
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from compose import SVG, require, read_json

S = "{%s}" % SVG
PAINT = set(("fill fill-opacity stroke stroke-width stroke-opacity stroke-linejoin "
             "stroke-linecap stroke-dasharray stroke-dashoffset opacity color "
             "font-family font-weight font-size font-style text-anchor letter-spacing "
             "dominant-baseline baseline-shift marker-start marker-mid marker-end").split())
SHAPES = set("g path rect circle ellipse line polygon polyline image use".split())
URL = re.compile(r"""url\(\s*(['"]?)#([^'"\s)]+)\1\s*\)""", re.I)


def tag(e):
    return e.tag.split("}")[-1]


def ids(root):
    table = {}
    for e in root.iter():
        key = e.get("id")
        if key is not None:
            require(key and key not in table, f"duplicate/empty id: {key!r}")
            table[key] = e
    return table


def static_svg(data, icon=False):
    require(b"<!DOCTYPE" not in data.upper() and b"\0" not in data, "use a UTF-8 SVG without DTD")
    root = ET.fromstring(data)
    require(root.tag in ("svg", S+"svg"), "expected SVG root")
    for e in root.iter():
        if "}" not in e.tag:
            e.tag = S + e.tag
        require(tag(e) not in {"script", "foreignObject", "animate", "animateTransform", "set"},
                "only static SVG is supported")
        require(not any(k.split("}")[-1].lower().startswith("on") for k in e.attrib),
                "event attributes unsupported")
        if icon:
            require(tag(e) not in {"image", "style"}, "use a self-contained vector icon with inline styles")
    return root


def local_refs(root, prefix=""):
    """Validate and optionally scope all IDs before mixing independent SVG trees."""
    table = ids(root)

    def mapped(key):
        require(key in table, f"unresolved local reference: {key}")
        return prefix+key

    def urls(value):
        require(not re.search(r"url\s*\(|@import", URL.sub("", value), flags=re.I),
                "external or complex CSS reference")
        return URL.sub(lambda m: "url(#"+mapped(m[2])+")", value)

    for e in root.iter():
        if tag(e) == "style":
            urls(e.text or "")
        for key, val in list(e.items()):
            if key == "id":
                v = mapped(val)
            elif key in ("aria-labelledby", "aria-describedby"):
                v = " ".join(mapped(k) for k in val.split())
            elif key.split("}")[-1] == "href":
                if tag(e) == "image" and val.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
                    continue
                require(val.startswith("#"), "resolve nonlocal href before editing")
                v = "#"+mapped(val[1:])
            elif key == "style" or key in PAINT or key in {"mask", "filter", "clip-path", "marker"}:
                v = urls(val)
            else:
                continue
            if prefix:
                e.set(key, v)


def set_attrs(e, attrs, css):
    require(isinstance(attrs, dict), "attrs must be an object")
    for name, raw in attrs.items():
        require(isinstance(raw, (int, float, str)) and not isinstance(raw, bool),
                f"invalid value for {name}")
        val = str(raw)
        require(val.strip() and not re.search(r"[;{}\\]|/\*|!important|@import", val, re.I),
                f"expected a simple property value: {name}")
        if name in PAINT:
            # Preserve unrelated inline declarations. Keep the targeted XML and CSS values in sync.
            old = e.get("style", "")
            marker = re.compile(r"^\s*"+re.escape(name)+r"\s*:", re.I)
            parts = [s for s in old.split(";") if s.strip()]
            matched = [s for s in parts if marker.match(s)]
            if matched or css or (name.startswith("font-") and re.search(r"(?:^|;)\s*font\s*:", old, re.I)):
                require(not re.search(r"""["'][^"']*;[^"']*["']|/\*|data:""", old),
                        "complex inline CSS; edit in a vector tool")
                parts = [s for s in parts if not marker.match(s)]
                important = any("!important" in s.lower() for s in matched)
                parts.append(name+":"+val+(" !important" if important else ""))
                e.set("style", ";".join(parts))
        elif name in ("x", "y", "dx", "dy"):
            require(tag(e) in {"text", "tspan"}, "only text position adjustments are supported")
        else:
            require(re.fullmatch(r"data-[a-z][a-z0-9_-]*", name) and name != "data-source-sha256",
                    f"unsupported attribute: {name}")
        e.set(name, val)


def replace_icon(target, op, data, table, number):
    require(tag(target) in SHAPES, "target a single glyph, not a page or text block")
    # A use may indirectly contain scientific labels, even when the use itself is a leaf.
    stack, seen = [target], set()
    while stack:
        child = stack.pop()
        if child in seen:
            continue
        seen.add(child)
        stack.extend(child)
        if tag(child) == "use":
            key = child.get("href", child.get("{http://www.w3.org/1999/xlink}href", ""))
            require(key.startswith("#") and key[1:] in table, "unresolved icon use")
            stack.append(table[key[1:]])
        require(tag(child) not in {"text", "tspan", "textPath", "style", "marker"},
                "icon target contains labels or shared content; select only the glyph")
        if child is not target:
            require(not {"data-node", "data-from", "data-to", "data-label-for"}.intersection(child.attrib),
                    "icon target includes other semantic elements")
    box = op["box"]
    require(isinstance(box, list) and len(box) == 4 and
            all(type(x) in (float, int) and isfinite(x) for x in box) and min(box[2:]) > 0,
            "box must be [x,y,positive width,positive height] in local coordinates")
    digest = sha256(data).hexdigest()
    require(op.get("sha256", digest) == digest, "unexpected asset SHA-256")
    icon = static_svg(data, icon=True)
    if any(tag(child) == "text" for child in icon.iter()):
        print(f"Review embedded labels and font in {op['asset']}.", file=sys.stderr)
    if not icon.get("viewBox"):
        wh = [re.fullmatch(r"(\d+(?:\.\d+)?)(?:px)?", icon.get(k, "")) for k in ("width", "height")]
        require(all(m and float(m[1]) > 0 for m in wh), "icon needs viewBox or width/height in px")
        icon.set("viewBox", "0 0 "+wh[0][1]+" "+wh[1][1])
    prefix = f"inst{number}-"
    while any(key.startswith(prefix) for key in table):
        prefix = "_"+prefix
    local_refs(icon, prefix)
    icon.attrib.update(dict(zip(("x", "y", "width", "height"), map(str, box))))
    icon.set("preserveAspectRatio", "xMidYMid meet")
    # Neutralize paint inherited from the displaced placeholder, as in a standalone file.
    for key, val in (("fill", "black"), ("stroke", "none"), ("color", "black"), ("stroke-width", "1")):
        icon.attrib.setdefault(key, val)
    target.tag = S+"g"
    target[:] = [c for c in target if tag(c) in {"title", "desc", "metadata"}]
    for key in list(target.attrib):
        if key.split("}")[-1] in {"x", "y", "width", "height", "cx", "cy", "r", "rx", "ry",
                                  "href", "x1", "x2", "y1", "y2", "points", "d", "preserveAspectRatio"}:
            del target.attrib[key]
    target.set("data-asset", Path(op["asset"]).stem)
    target.set("data-source-sha256", digest)
    target.append(icon)


def edit(src, instructions, output, assets):
    require(output.suffix.lower() == ".svg" and output not in (src, instructions),
            "write a separate .svg copy")
    root = static_svg(src.read_bytes())
    table, nodes = ids(root), list(root.iter())
    css = any(tag(n) == "style" for n in nodes)
    if css:
        print("Review stylesheet cascade and inherited styles on the rendered result.", file=sys.stderr)
    plan = read_json(instructions)
    require(isinstance(plan, dict) and set(plan) == {"edits"} and
            isinstance(plan["edits"], list) and plan["edits"], "expected a nonempty edits array")
    pending, targets = [], set()
    for op in plan["edits"]:
        require(isinstance(op, dict) and set(op) <= {"target","attrs","old","text","asset","box","sha256"},
                "invalid edit keys")
        ref = op["target"]
        if type(ref) is int:
            require(0 <= ref < len(nodes), f"index outside source: {ref}")
            node = nodes[ref]
        else:
            require(isinstance(ref, str) and ref in table, f"unknown source id: {ref}")
            node = table[ref]
        require(node not in targets, f"duplicate target {ref}; combine edits in one record")
        require(("old" in op) == ("text" in op) and ("asset" in op) == ("box" in op)
                and ("sha256" not in op or "asset" in op), "pair old/text and asset/box")
        require(op.get("attrs") or "text" in op or "asset" in op, f"empty edit: {ref}")
        targets.add(node)
        pending.append((node, op))
    for number, (node, op) in enumerate(pending):
        if "text" in op:
            require(tag(node) in {"text","tspan"} and not len(node) and node.text == op["old"],
                    f"{op['target']}: select a leaf with exact old text")
            require(isinstance(op["text"], str) and op["text"].strip(), "empty replacement text")
            node.text = op["text"]
        if "asset" in op:
            require(not any(c is not node and c in targets for c in node.iter()), "overlapping icon edits")
            path = (assets/op["asset"]).resolve()
            require(assets in path.parents and path.suffix.lower() == ".svg" and path != output,
                    "provide a local SVG under the asset directory")
            replace_icon(node, op, path.read_bytes(), table, number)
        set_attrs(node, op.get("attrs", {}), css)
    local_refs(root)
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    ET.fromstring(data)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    print(output.name, len(pending), "edits; sha256", sha256(data).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "edits", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--assets", type=Path, help="default: edits file directory")
    args = parser.parse_args()
    try:
        edit(args.source.resolve(), args.edits.resolve(), args.output.resolve(),
             (args.assets or args.edits.parent).resolve())
    except (ValueError, KeyError, OSError, TypeError, OverflowError, ET.ParseError) as exc:
        raise SystemExit(f"native: {exc}")
