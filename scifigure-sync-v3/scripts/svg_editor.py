"""Local SVG editing primitives. Resolve simple static CSS before merging trees."""
import base64
import copy
from hashlib import sha256
import math
import re
import xml.etree.ElementTree as ET

from compose import SVG, require
from inspect_case import tag

S = "{" + SVG + "}"
XL = "{http://www.w3.org/1999/xlink}href"
INK = set(("fill fill-opacity fill-rule stroke stroke-width stroke-opacity stroke-linejoin "
           "stroke-linecap stroke-miterlimit stroke-dasharray stroke-dashoffset color "
           "font-family font-weight font-size font-style font-variant text-anchor letter-spacing "
           "word-spacing dominant-baseline visibility shape-rendering text-rendering "
           "marker marker-start marker-mid marker-end paint-order clip-rule").split())
PROPS = INK | set(("opacity display baseline-shift alignment-baseline stop-color stop-opacity "
                   "filter mask clip-path clip-rule vector-effect pointer-events overflow "
                   "color-interpolation color-interpolation-filters text-decoration").split())
REF = re.compile(r"""url\(\s*(['"]?)#([^'"\s)]+)\1\s*\)""", re.I)
SHAPES = set("g path rect circle ellipse line polygon polyline image use svg".split())


def ids(root):
    out = {}
    for e in root.iter():
        key = e.get("id")
        if key is not None:
            require(key and key not in out, f"duplicate/empty SVG id {key!r}")
            out[key] = e
    return out


def href(e):
    return e.get("href", e.get(XL, ""))


def check_url(value):
    require(not re.search(r"url\s*\(|@import|expression\s*\(|javascript:|\\", REF.sub("", value), re.I),
            "use only static local references")


def references(e):
    for k, v in e.items():
        if k.split("}")[-1] == "href" and v.startswith("#"):
            yield v[1:]
        if k in {"aria-labelledby", "aria-describedby"}:
            yield from v.split()
        if k in PROPS or k == "style":
            yield from (m[2] for m in REF.finditer(v))


def scope(root, prefix=""):
    table = ids(root)
    for e in root.iter():
        for ref in references(e):
            require(ref in table, f"unresolved local reference #{ref}")
        if prefix:
            for k, v in list(e.items()):
                if k == "id":
                    e.set(k, prefix+v)
                elif k.split("}")[-1] == "href" and v.startswith("#"):
                    e.set(k, "#"+prefix+v[1:])
                elif k in {"aria-labelledby", "aria-describedby"}:
                    e.set(k, " ".join(prefix+i for i in v.split()))
                elif k in PROPS:
                    e.set(k, REF.sub(lambda m: "url(#"+prefix+m[2]+")", v))


def declarations(value):
    check_url(value)
    for item in value.split(";"):
        if not item.strip():
            continue
        key, sep, val = item.partition(":")
        key = key.strip().lower()
        require(sep and key in PROPS and "var(" not in val and not any(x in val for x in "{}"),
                f"resolve unsupported CSS property {key} in a static SVG copy")
        simple = re.sub(r"\s*!important\s*$", "", val, flags=re.I)
        yield key, simple.strip(), int(simple != val)


def compile_selector(value):
    # Restricted CSS type, class, id, compound, descendant and child selectors.
    parts = re.sub(r"\s*>\s*", " > ", value.strip()).split()
    atoms = []
    weight = [0, 0, 0]
    for part in parts:
        if part == ">":
            require(atoms and atoms[-1] is not None, "bad CSS selector")
            atoms.append(None)
            continue
        keys = re.findall(r"[*]|[.#]?[\w-]+", part)
        require("".join(keys) == part, f"resolve unsupported selector {value}")
        for k in keys:
            if k != "*":
                weight[0 if k.startswith("#") else 1 if k.startswith(".") else 2] += 1
        atoms.append(keys)
    require(atoms and atoms[-1] is not None, "bad CSS selector")
    def test(e, parents, i=len(atoms)-1):
        if e is None:
            return False
        for part in atoms[i]:
            if part == "*":
                continue
            if part[0] == "#":
                if e.get("id") != part[1:]:
                    return False
            elif part[0] == ".":
                if part[1:] not in e.get("class", "").split():
                    return False
            elif tag(e) != part:
                return False
        if not i:
            return True
        p = parents.get(e)
        if atoms[i-1] is None:
            return test(p, parents, i-2)
        while p is not None:
            if test(p, parents, i-1):
                return True
            p = parents.get(p)
        return False
    return test, tuple(weight)


def resolve_css(root):
    parents = {c: p for p in root.iter() for c in p}
    sheets = [e for e in root.iter() if tag(e) == "style"]
    rules = []
    for sheet in sheets:
        data = re.sub(r"/\*.*?\*/", "", sheet.text or "", flags=re.S)
        check_url(data)
        rule = r"([^{}]+)\{([^{}]*)\}"
        require(not re.sub(rule, "", data).strip(), "flatten complex CSS before editing")
        for selectors, block in re.findall(rule, data):
            props = list(declarations(block))
            for sel in selectors.split(","):
                match, spec = compile_selector(sel)
                rules.append((match, spec, props))
    for e in root.iter():
        best = {}
        def add(props, specificity):
            for k, v, flag in props:
                order = (flag,)+specificity
                if k not in best or order >= best[k][0]:
                    best[k] = (order, v)
        for match, spec, props in rules:
            if match(e, parents):
                add(props, (0,)+spec)
        if "style" in e.attrib:
            add(declarations(re.sub(r"/\*.*?\*/", "", e.attrib.pop("style"), flags=re.S)), (1,0,0,0))
        for k, (_, value) in best.items():
            e.set(k, value)
    for sheet in sheets:
        parents[sheet].remove(sheet)


def parse(raw, auto=True):
    require(b"<!DOCTYPE" not in raw.upper() and b"\0" not in raw, "use UTF-8 SVG without DTD")
    root = ET.fromstring(raw)
    require(root.tag in ("svg", S+"svg"), "expected SVG")
    for e in root.iter():
        if "}" not in e.tag:
            e.tag = S + e.tag
        require(tag(e) not in {"script","foreignObject","animate","animateMotion","animateTransform",
                                "set","discard","mpath","handler","iframe","audio","video"},
                "static SVG only")
        for k, value in e.items():
            name = k.split("}")[-1].lower()
            require(not name.startswith("on") and name not in {"base","src"}, "inactive SVG only")
            if name == "href" and not value.startswith("#"):
                require(tag(e) == "image" and value.startswith("data:image/png;base64,"),
                        "embed a local PNG or use an internal vector reference")
                decoded = base64.b64decode("".join(value.split(",",1)[1].split()), validate=True)
                require(decoded.startswith(b"\x89PNG\r\n\x1a\n") and decoded.endswith(b"IEND\xaeB\x60\x82"),
                        "invalid embedded PNG")
            elif k in PROPS or k == "style":
                check_url(value)
    resolve_css(root)
    scope(root)
    if auto:
        taken = ids(root)
        for i, e in enumerate(root.iter()):
            if e.get("id") or tag(e) not in SHAPES|{"text","tspan","marker"}:
                continue
            key = f"fig-{tag(e)}{i}"
            while key in taken:
                key = "_"+key
            e.set("id", key)
            taken[key] = e
    return root


def parents_of(root):
    return {c:p for p in root.iter() for c in p}


def effective(root):
    inherited = {}
    for e in root.iter():
        values = inherited.get(e, {})
        current = dict(values)
        for k, v in e.items():
            if k in INK and v != "inherit":
                current[k] = v
        inherited[e] = current
        for child in e:
            inherited[child] = current
    return inherited


def set_attrs(node, attrs):
    for key, value in attrs.items():
        require(key in PROPS or key in {"x","y","dx","dy","rx","ry","transform"},
                f"unsupported override {key}")
        value = str(value)
        check_url(value)
        require(value and not any(c in value for c in ";{}"), "expected a simple presentation value")
        node.set(key, value)


def box_string(box):
    require(len(box)==4 and all(type(x) in (float,int) and math.isfinite(x) for x in box)
            and min(box[2:]) > 0, "need positive local bounds [x,y,w,h]")
    return " ".join(format(n,".12g") for n in box)


def check_glyph(node, table):
    require(tag(node) in SHAPES, "select a single symbol")
    todo, seen = [node], set()
    while todo:
        e = todo.pop()
        if e in seen:
            continue
        seen.add(e)
        require(tag(e) not in {"text","tspan","textPath","marker"} and "data-from" not in e.attrib,
                f"{node.get('id')} contains text or a connector; isolate just the icon")
        if tag(e) == "use":
            todo.append(table[href(e)[1:]])
        todo.extend(e)


def isolated(root, node, box):
    """Keep the glyph in local coordinates; export just its dependencies."""
    table = ids(root)
    check_glyph(node, table)
    # The geometric box excludes stroke joins. Preserve that ink when embedded.
    cont = ET.Element(S+"svg", viewBox=box_string(box), width=str(box[2]), height=str(box[3]), overflow="visible")
    result = copy.deepcopy(node)
    result.attrib.pop("transform", None)
    result.tail = None
    inherited = effective(root)
    for k,v in inherited[node].items():
        if result.get(k,"inherit") == "inherit":
            result.set(k,v)
    # Traverse source references, copying defs in source order, once per definition.
    needed = {node}
    live = set(node.iter())
    # The exported root may have acquired paint-server URLs from ancestors.
    todo = list(live)+[result]
    while todo:
        e = todo.pop()
        for ref in references(e):
            dep = table[ref]
            if dep in live:
                continue
            require(dep is not root and node not in set(dep.iter()), "recursive asset reference")
            needed.add(dep)
            for child in dep.iter():
                if child not in live:
                    todo.append(child)
                    live.add(child)
    if len(needed)>1:
        parents = parents_of(root)
        defs = ET.SubElement(cont,S+"defs")
        for dep in root.iter():
            if dep not in needed or dep is node or parents.get(dep) in live:
                continue
            defs.append(copy.deepcopy(dep))
    cont.append(result)
    scope(cont)
    return cont


def place(node, slot, data, table, number):
    """Use an independent vector subtree per instance, never shared scientific text."""
    check_glyph(node,table)
    icon = parse(data, auto=False)
    if not icon.get("viewBox"):
        wh = [re.fullmatch(r"(\d+(?:\.\d+)?)(?:px)?",icon.get(k,"")) for k in ("width","height")]
        require(all(m and float(m[1]) > 0 for m in wh), "asset needs viewBox or dimensions")
        icon.set("viewBox",f"0 0 {wh[0][1]} {wh[1][1]}")
    prefix = f"s{number}-"
    while any(k.startswith(prefix) for k in table):
        prefix = "_"+prefix
    scope(icon, prefix)
    icon.attrib.update(zip(("x","y","width","height"),box_string(slot["box"]).split()))
    icon.set("preserveAspectRatio","xMidYMid meet")
    # CSS already inlined. Reset inherited host styles so inserted diagram art is stable.
    for k,v in {"fill":"black","stroke":"none","stroke-width":"1","color":"black",
                "stroke-dasharray":"none","stroke-linecap":"butt","stroke-linejoin":"miter"}.items():
        icon.attrib.setdefault(k,v)
    node.tag = S+"g"
    node[:] = [c for c in node if tag(c) in {"title","desc","metadata"}]
    for k in list(node.attrib):
        if not (k.startswith(("data-","aria-")) or k in
                {"id","transform","clip-path","mask","visibility","display","role"}):
            del node.attrib[k]
    node.set("data-source-sha256",sha256(data).hexdigest())
    node.set("data-asset",str(slot.get("asset") or slot["stage"]))
    node.append(icon)

