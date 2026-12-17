"""Edit reviewed SVG targets or compose a new panel. No semantic inference."""
import base64
import copy
import math
import re
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from common import asset_key, need, sha

SVG = "http://www.w3.org/2000/svg"
S = "{" + SVG + "}"
XL = "{http://www.w3.org/1999/xlink}href"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XL[1:].split("}")[0])
URL = re.compile(r"""url\(\s*(['"]?)#([^\s)'"]+)\1\s*\)""", re.I)
PAINT = set(("fill stroke color stroke-width stroke-linecap stroke-linejoin stroke-dasharray "
             "fill-opacity stroke-opacity font-family font-weight font-size font-style text-anchor "
             "letter-spacing stop-color marker-start marker-end").split())
CSS = PAINT | set(("opacity display visibility fill-rule stroke-dashoffset stroke-miterlimit "
                   "baseline-shift alignment-baseline dominant-baseline word-spacing clip-path "
                   "clip-rule mask filter marker-start marker-end marker-mid marker stop-opacity "
                   "paint-order vector-effect overflow shape-rendering text-rendering").split())


def tag(e):
    return e.tag.split("}")[-1]


def flatten_css(root):
    """Apply simple compound selectors and specificity separately in each document."""
    rules = []
    for parent in list(root.iter()):
        for sheet in parent.findall(S + "style"):
            css = re.sub(r"/\*.*?\*/", "", sheet.text or "", flags=re.S)
            rule = r"([^{}]+)\{([^{}]*)\}"
            need(not re.sub(rule, "", css).strip(), "flatten nested CSS first")
            for selectors, declarations in re.findall(rule, css):
                for sel in selectors.split(","):
                    tokens = re.findall(r"[.#]?[\w-]+|\*", sel)
                    need(tokens and "".join(tokens) == sel.strip(), f"flatten CSS selector {sel}")
                    rules.append((tokens, (0, sel.count("#"), sel.count("."), int(tokens[0][0] not in ".#*")), declarations))
            parent.remove(sheet)
    for e in root.iter():
        keys = {"*", tag(e), "#" + e.get("id", "")} | {"." + s for s in e.get("class", "").split()}
        blocks = [(spec, block) for tokens, spec, block in rules if keys.issuperset(tokens)]
        blocks.append(((1,), e.attrib.pop("style", "")))
        best = {}
        for spec, block in blocks:
            for pair in re.sub(r"/\*.*?\*/", "", block, flags=re.S).split(";"):
                if not pair.strip():
                    continue
                key, _, val = pair.partition(":")
                key = key.strip().lower()
                need(key in CSS and val.strip() and "var(" not in val, f"flatten CSS {pair}")
                val, important = re.subn(r"\s*!important\s*$", "", val, flags=re.I)
                rank = (important,) + spec
                if key not in best or rank >= best[key]:
                    best[key] = rank
                    e.set(key, val.strip())


def parse(raw, flatten=False, auto=False, _depth=0):
    """Read static UTF-8 SVG. Never load referenced files or network resources."""
    need(not re.search(rb"\x00|<!DOCTYPE|<\?xml-stylesheet", raw, re.I), "use UTF-8 SVG without DTD/external CSS")
    try:
        root = ET.fromstring(raw.decode("utf-8-sig"))
    except ET.ParseError as err:
        raise ValueError(str(err)) from err
    need(root.tag in ("svg", S + "svg"), "expected SVG")
    ids = set()
    for e in root.iter():
        if "}" not in e.tag:
            e.tag = S + e.tag
        need(tag(e).lower() not in {"script","foreignobject","set","discard","handler","iframe",
             "audio","video","link","object","embed"} and not tag(e).lower().startswith("animate"), "static SVG only")
        if "id" in e.attrib:
            need(e.get("id") and e.get("id") not in ids, f"duplicate/empty SVG id {e.get('id')}")
            ids.add(e.get("id"))
        for k, v in list(e.items()) + ([("style", e.text or "")] if tag(e) == "style" else []):
            k = k.split("}")[-1].lower()
            need(not k.startswith("on") and k not in {"base","src"}, "active SVG attribute")
            if k == "href" and not v.startswith("#"):
                kind, _, data = v.partition(",")
                sig = {"data:image/png;base64": b"\x89PNG\r\n\x1a\n", "data:image/jpeg;base64": b"\xff\xd8"}.get(kind)
                need(tag(e) == "image" and (sig or (kind == "data:image/svg+xml;base64" and _depth < 3)),
                     "embed a static image or use a local #id")
                decoded = base64.b64decode("".join(data.split()), validate=True)
                if sig:
                    need(decoded.startswith(sig), "invalid image signature")
                else:
                    parse(decoded, _depth=_depth+1)
            if k in CSS or k in ("style","cursor","shape-inside","shape-subtract","color-profile"):
                clean = URL.sub("", re.sub(r"/\*.*?\*/", "", v, flags=re.S))
                need(not re.search(r"url\s*\(|@|\\|javascript:|expression\s*\(", clean, re.I), "nonlocal CSS")
    if auto:
        for i, e in enumerate(root.iter()):
            if "id" not in e.attrib:
                key = f"v5-{tag(e)}-{i}"
                while key in ids:
                    key = "_" + key
                e.set("id", key)
                ids.add(key)
    if flatten:
        flatten_css(root)
    return root


def scope(root, prefix=""):
    ids = {e.get("id") for e in root.iter() if "id" in e.attrib}
    def ref(key):
        need(key in ids, f"missing local reference #{key}")
        return prefix + key
    for e in root.iter():
        for k, v in list(e.items()):
            if k == "id":
                e.set(k, prefix + v)
            elif k in ("href", XL) and v.startswith("#"):
                e.set(k, "#" + ref(v[1:]))
            elif k in CSS:
                e.set(k, URL.sub(lambda m: "url(#" + ref(m[2]) + ")", v))
            elif k in ("aria-labelledby", "aria-describedby"):
                e.set(k, " ".join(map(ref, v.split())))


def nums(value):
    return [float(x) for x in re.split(r"[,\s]+", value.strip()) if x]


def fmt(n):
    need(math.isfinite(n), "non-finite coordinate")
    return format(n, ".12g")


def rect(box):
    need(len(box) == 4 and min(box[2:]) > 0, f"invalid bounds {box}")
    return dict(zip(("x","y","width","height"), map(fmt, box)))


def frame(node, parents):
    """Map local coordinates into final pixels, including the target's transform."""
    chain = []
    while node is not None:
        chain.append(node)
        node = parents.get(node)
    sx = sy = 1
    tx = ty = 0
    for e in reversed(chain):
        expr = e.get("transform", "")
        pattern = r"(translate|scale|matrix)\s*\(([^()]*)\)"
        need(not re.sub(pattern, "", expr).strip(" ,\t\n"), "rotation/skew needs local_box")
        for op, raw in re.findall(pattern, expr):
            a = nums(raw)
            if op == "matrix":
                need(len(a) == 6 and a[1] == a[2] == 0, "rotation/skew needs local_box")
                dx, dy, ax, ay = a[4], a[5], a[0], a[3]
            else:
                need(len(a) in (1,2), "invalid transform")
                dx, dy, ax, ay = (a[0], (a+[0])[1], 1, 1) if op == "translate" else (0, 0, a[0], a[-1])
            tx, ty, sx, sy = tx + dx*sx, ty + dy*sy, sx*ax, sy*ay
        if tag(e) == "svg" and (e is not chain[0] or len(chain) == 1):
            dx, dy = [float(e.get(k, "0").removesuffix("px")) for k in ("x","y")]
            tx, ty = tx + sx*dx, ty + sy*dy
            if "viewBox" in e.attrib:
                x, y, w, h = nums(e.get("viewBox"))
                W, H = [float(e.get(k, "").removesuffix("px")) for k in ("width","height")]
                u, v = W/w, H/h
                align = e.get("preserveAspectRatio", "xMidYMid meet")
                if align != "none":
                    u = v = (max if "slice" in align else min)(u,v)
                    tx += sx*(W-u*w)*(1 if "xMax" in align else .5 if "xMid" in align else 0)
                    ty += sy*(H-v*h)*(1 if "YMax" in align else .5 if "YMid" in align else 0)
                tx, ty, sx, sy = tx - sx*u*x, ty - sy*v*y, sx*u, sy*v
    need(sx and sy, "zero scale")
    return sx, sy, tx, ty


def label(node, row, style, parents):
    need(tag(node) == "text", "target one text node")
    size = style.get("sizes", {}).get(row["role"])
    if size is not None:
        size = fmt(float(size)/abs(frame(node, parents)[1]))
    slots, scripts = [], set()
    def collect(e, script=False):
        script |= e is not node and (e.get("baseline-shift", "0") not in ("0","0%","baseline") or
                                     e.get("dy", "0") not in ("0","0px"))
        if script:
            scripts.add(e)
        for k, v in (("font-size", None if script else size), ("font-family", style.get("font")), ("fill", style.get("text"))):
            if v is not None:
                e.set(k, str(v))
        slots.append((e, "text", e.text or ""))
        for child in e:
            if tag(child) == "tspan":
                collect(child, script)
            else:
                need(tag(child) in ("title","desc"), "isolate text/tspan before editing")
            slots.append((child, "tail", child.tail or ""))
    collect(node)
    old, new = "".join(v for _, _, v in slots), row["text"]
    need(row.get("old", old) == old, f"{row['id']} original text is {old!r}")
    if not old:
        node.text = new
    elif old != new:
        # Keep matching runs in place, including nested formula suffixes and tails.
        owner = [i for i, (_, _, v) in enumerate(slots) for _ in v]
        result = [""] * len(slots)
        for op, i, j, a, b in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if op == "equal":
                for p in range(i, j):
                    result[owner[p]] += old[p]
            else:
                slot = owner[i] if i < len(owner) else len(slots)-1
                if op == "insert" and slots[slot][0] in scripts and slots[slot][1] == "text" and (i == 0 or owner[i-1] != slot):
                    slot -= 1
                result[slot] += new[a:b]
        for (e, field, _), value in zip(slots, result):
            setattr(e, field, value)


def place(node, row, asset, prefix, ops, parents):
    need(tag(node) in "g path rect circle ellipse line polygon polyline image use svg".split() and
         all(tag(c) not in ("text", "tspan", "marker") and not {"data-from","data-source","marker-end",
             "marker-start","data-v5-id"}.intersection(c.attrib) for c in list(node.iter())[1:]),
         f"{row['id']}: isolate just the glyph, preserving labels and edges")
    raw, mime = asset["data"], asset["mime"]
    digest = sha(raw)
    need(digest == asset["sha256"], f"{row['id']}: asset digest mismatch")
    if mime == "image/svg+xml" and row["id"] not in ops.get("embed", []):
        icon = parse(raw, flatten=True)
        scope(icon, prefix)
        if "viewBox" not in icon.attrib:
            w, h = [float(icon.get(k, "").removesuffix("px")) for k in ("width", "height")]
            need(min(w,h) > 0, "asset needs positive viewBox/dimensions")
            icon.set("viewBox", f"0 0 {w} {h}")
        for k,v in {"fill":"black","stroke":"none","stroke-width":"1","color":"black","stroke-dasharray":"none",
                    "stroke-linecap":"butt","stroke-linejoin":"miter","fill-opacity":"1","stroke-opacity":"1"}.items():
            icon.attrib.setdefault(k, v)
    else:
        icon = ET.Element(S+"image", {XL: f"data:{mime};base64," + base64.b64encode(raw).decode()})
    if "local_box" in row:
        x,y,w,h = row["local_box"]
    else:
        x,y,w,h = row["box"]
        sx,sy,tx,ty = frame(node, parents)
        x,y,w,h = (x-tx)/sx, (y-ty)/sy, w/sx, h/sy
        x,y,w,h = min(x,x+w), min(y,y+h), abs(w), abs(h)
    icon.attrib.update(rect([x,y,w,h]))
    node.tag = S+"g"
    node[:] = [c for c in node if tag(c) in ("title","desc","metadata")]
    for key in list(node.attrib):
        if not key.startswith(("data-","aria-")) and key not in ("id","role","transform","clip-path","mask","visibility","display","opacity"):
            del node.attrib[key]
    node.set("data-v5-sha", digest)
    if row["id"] in ops.get("mirror", []):
        node = ET.SubElement(node, S+"g", transform=f"translate({fmt(2*x+w)} 0) scale(-1 1)")
    node.append(icon)


def arrow(node, row, style, parents, table, prefix):
    color = style.get("arrow", style.get("text", "black"))
    width = style.get("stroke", 2)
    node.set("stroke", color)
    node.set("stroke-width", fmt(width/abs(frame(node, parents)[1])))
    if tag(node) == "polyline" and not node.get("points"):
        points = row["points"]
        need(len(points) >= 2 and points[-1] != points[-2], "arrow needs distinct final points")
        node.set("points", " ".join(fmt(x)+","+fmt(y) for x,y in points))
        node.set("fill", "none")
        marker = ET.Element(S+"marker", id=prefix, markerWidth="5", markerHeight="5", refX="5", refY="2.5", orient="auto")
        ET.SubElement(marker, S+"path", d="M0 0L5 2.5L0 5Z", fill=color)
        ET.SubElement(parents[node], S+"defs").append(marker)
        node.set("marker-end", f"url(#{prefix})")
    else:
        for side in ("marker-start","marker-end"):
            ref = URL.fullmatch(node.get(side, ""))
            if ref:
                marker = copy.deepcopy(table[ref[2]])
                scope(marker, prefix + side)
                for e in marker.iter():
                    for k in ("fill","stroke"):
                        if e.get(k, "none") != "none":
                            e.set(k, color)
                marker.attrib.setdefault("fill", color)
                ET.SubElement(parents[node], S+"defs").append(marker)
                node.set(side, "url(#"+marker.get("id")+")")


def draw(fig, ops, style, assets, base):
    w, h = fig["size"]
    root = parse(base, flatten=True, auto=True) if base is not None else ET.Element(S+"svg", viewBox=f"0 0 {w} {h}")
    root.attrib.update(width=str(w), height=str(h))
    parents = {c:p for p in root.iter() for c in p}
    table = {e.get("id"):e for e in root.iter() if e.get("id")}
    targets = {o["id"]:o.get("target", o["id"]) for o in fig.get("objects", [])}
    for key, attrs in ops.get("paint", {}).items():
        need(key in table and set(attrs) <= PAINT, f"invalid paint override {key}")
        table[key].attrib.update({k:str(v) for k,v in attrs.items()})
    layer = ET.Element(S+"g")
    parents[layer] = root
    sx,sy,tx,ty = frame(root, parents)
    if (sx,sy,tx,ty) != (1,1,0,0):
        layer.set("transform", "matrix("+" ".join(map(fmt, [1/sx,0,0,1/sy,-tx/sx,-ty/sy]))+")")
    if base is None and "background" in style:
        ET.SubElement(layer, S+"rect", rect([0,0,w,h]), fill=style["background"])
    for patch in ops.get("clear", []):
        ET.SubElement(layer, S+"rect", rect(patch["box"]), fill=patch["fill"])

    claimed = set()
    for kind in ("edges","objects","labels"):
        for row in fig.get(kind, []):
            key = row["id"]
            target = row.get("target", key)
            need(target not in claimed, f"two bindings to #{target}")
            claimed.add(target)
            prefix = f"sf{len(claimed)}-"
            while any(i.startswith(prefix) for i in table):
                prefix = "_" + prefix
            new = target not in table
            if new:
                need(base is None or key in ops.get("add", []) or (kind == "labels" and "at" in row) or
                     (kind == "edges" and "points" in row), f"missing target {target}")
                node = ET.SubElement(layer, S+{"objects":"g","edges":"polyline","labels":"text"}[kind], id=target)
                parents[node] = layer
            else:
                node = table[target]
                need(node is not root and node in root.iter(), f"removed or invalid target {target}")
                ancestor = node
                while ancestor is not None:
                    need(tag(ancestor) not in ("defs","marker","symbol","mask","clipPath","pattern"), f"target instance, not definition: {target}")
                    ancestor = parents.get(ancestor)
            node.set("data-v5-id", key)
            def check(attr, *values):
                old = node.get(attr)
                if old is not None and old not in values:
                    need(ops.get("resolve", {}).get(key, {}).get(attr) == old,
                         f"{key}: {attr}={old!r} conflicts with {values}")
                    node.set(attr, values[0])
                return old is not None
            if kind == "objects":
                k = asset_key(row)
                for field in ("role","class","stage","state"):
                    check("data-"+field, row.get(field, row["class"]))
                check("data-v5-key", k)
                node.set("data-v5-key", k)
                if row.get("preserve"):
                    need(not new, "cannot preserve missing object")
                    node.attrib.pop("data-v5-sha", None)
                else:
                    need(k in assets, f"missing asset {k}")
                    place(node, row, assets[k], prefix, ops, parents)
            elif kind == "labels":
                check("data-role", row["role"])
                if new:
                    x,y = row["at"]
                    node.attrib.update(x=fmt(x), y=fmt(y), **{"text-anchor":row.get("anchor","middle")})
                label(node, row, {} if key in ops.get("keep_style", []) else style, parents)
            else:
                bound = []
                for field, alias in (("from","source"),("to","target")):
                    dest = row[field]
                    bound.append(any([check("data-"+name, dest, targets[dest]) for name in (field,alias)]))
                if new or all(bound) or key in ops.get("verify_edges", []):
                    node.attrib.update({"data-from":row["from"], "data-to":row["to"]})
                if new or ops.get("style_edges") and key not in ops.get("keep_style", []):
                    arrow(node, row, style, parents, table, prefix)
    if len(layer):
        root.append(layer)
    scope(root)
    out = ET.tostring(root, encoding="utf-8")
    parse(out)
    return out
