"""Compile a series plan into independent, editable SVGs. Never infer case content."""
import argparse
import base64
from collections import Counter
from hashlib import sha256
import json
from math import hypot, isfinite
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
XL = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XL)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read_json(path):
    def unique(pairs):
        result = {}
        for key, val in pairs:
            require(key not in result, f"duplicate key {key}")
            result[key] = val
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def element(parent, tag, **attrs):
    return ET.SubElement(parent, "{%s}%s" % (SVG, tag),
                         {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def load_assets(plan, root, needed):
    raw = {}
    for key, meta in plan["assets"].items():
        path = (root / meta["file"]).resolve()
        require(root in path.parents, f"{key}: outside asset root")
        if key not in needed and not path.exists() and meta.get("sha256"):
            print(f"{key}: unused source absent; retaining historical digest only", file=sys.stderr)
            continue
        data = path.read_bytes()
        digest = sha256(data).hexdigest()
        require(data and meta.get("sha256", digest) == digest, f"{key}: asset bytes changed or empty")
        meta["sha256"] = digest
        raw[key] = data
    for stage, key in plan["stage_map"].items():
        require(key in plan["assets"], f"stage {stage}: unknown asset {key}")
    return raw


def put_asset(parent, meta, data, box, prefix):
    """Use the same bytes for every raster instance. Scope simple vector ids per instance."""
    x, y, w, h = box
    ext = Path(meta["file"]).suffix.lower()
    if ext == ".svg":
        require(b"<!DOCTYPE" not in data.upper(), "supply a standalone SVG without DTD")
        root = ET.fromstring(data)
        require(root.tag == "{%s}svg" % SVG and "viewBox" in root.attrib,
                "inline SVG needs xmlns and viewBox")
        ids = {v.get("id"): prefix + v.get("id") for v in root.iter() if v.get("id")}
        require(len(ids) == sum("id" in v.attrib for v in root.iter()), "duplicate or empty SVG id")
        for v in root.iter():
            require(v.tag.split("}")[-1] not in {"script", "style", "foreignObject", "animate", "set"},
                    "use a static, presentation-attribute SVG without stylesheet")
            for k, value in list(v.attrib.items()):
                name = k.split("}")[-1].lower()
                require(not name.startswith("on"), "remove event attributes")
                if name == "href":
                    require(value.startswith("#") and value[1:] in ids, "unresolved or external SVG href")
                    v.set(k, "#" + ids[value[1:]])
                elif k == "id":
                    v.set(k, ids[value])
                elif "url(" in value.lower():
                    value = re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + ids[m[1]] + ")", value)
                    require("url(" not in re.sub(r"url\(#[^)]+\)", "", value).lower(),
                            "unsupported SVG paint reference")
                    v.set(k, value)
        root.attrib.update(x=str(x), y=str(y), width=str(w), height=str(h),
                           preserveAspectRatio="xMidYMid meet")
        parent.append(root)
    else:
        mime = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}.get(ext)
        require(mime and data.startswith(b"\x89PNG\r\n\x1a\n" if mime == "png" else b"\xff\xd8"),
                f"{meta['file']}: expected PNG, JPEG or simple SVG")
        image = element(parent, "image", x=x, y=y, width=w, height=h, preserveAspectRatio="xMidYMid meet")
        image.set("{%s}href" % XL, "data:image/" + mime + ";base64," + base64.b64encode(data).decode())


def check_box(box, size):
    x, y, w, h = box
    require(all(isfinite(t) for t in box) and x >= 0 and y >= 0 and w > 0 and h > 0
            and x+w <= size[0] and y+h <= size[1], f"invalid box {box} on {size}")


def center(box):
    x, y, w, h = box
    return x+w/2, y+h/2


def port(box, target, gap):
    x, y = center(box)
    dx, dy = target[0]-x, target[1]-y
    length = hypot(dx, dy)
    require(length > 0, "waypoint equals node center")
    scale = 1 / max(abs(2*dx/box[2]), abs(2*dy/box[3])) + gap/length
    require(scale < 1, "no space for connector, adjust boxes or via")
    return (x+dx*scale, y+dy*scale)


def edge(group, rec, boxes, style, index, size):
    a, b = rec["from"], rec["to"]
    via = rec.get("via", [])
    start, end = boxes[a], boxes[b]
    points = [port(start, via[0] if via else center(end), style["gap"]), *via,
              port(end, via[-1] if via else center(start), style["gap"])]
    require(all(0 <= x <= size[0] and 0 <= y <= size[1] for x, y in points), "edge off canvas")
    x, y = points[-1]
    dx, dy = x-points[-2][0], y-points[-2][1]
    L = hypot(dx, dy)
    head = style["head"] if rec.get("arrow", True) else 0
    require(L > head and (via or dx*(center(end)[0]-center(start)[0]) +
                          dy*(center(end)[1]-center(start)[1]) > 0), f"{a} -> {b}: no arrow space")
    ux, uy = dx/L, dy/L
    g = element(group, "g", id=f"edge-{index}", data_from=a, data_to=b, data_role=rec.get("role","main"))
    color = style["color"]
    if head:
        bx, by = x-head*ux, y-head*uy
        px, py = -.46*head*uy, .46*head*ux
        element(g, "polygon", points=f"{x},{y} {bx+px},{by+py} {bx-px},{by-py}", fill=color)
        points[-1] = (bx+.15*head*ux, by+.15*head*uy)
    line = element(g, "polyline", points=" ".join(f"{i},{j}" for i, j in points),
                   stroke=color, stroke_width=style["width"], stroke_linejoin="round", fill="none")
    if style.get("dash"):
        line.set("stroke-dasharray", style["dash"])


def draw(plan, fig, raw):
    style, sm = plan["style"], plan["stage_map"]
    w, h = size = fig["size"]
    require(w > 0 and h > 0 and isfinite(w+h), "bad canvas size")
    root = ET.Element("{%s}svg" % SVG, width=str(w), height=str(h), viewBox=f"0 0 {w} {h}")
    element(root, "title").text = fig.get("title", fig["id"])
    if style["background"] != "none":
        element(root, "rect", width=w, height=h, fill=style["background"], id="background")
    for i, rec in enumerate(fig.get("layers", [])):
        check_box(rec["box"], size)
        key = rec["asset"]
        g = element(root, "g", id=f"layer-{i}", data_asset=key)
        put_asset(g, plan["assets"][key], raw[key], rec["box"], f"l{i}-")
    edges = element(root, "g", id="connections")
    nodes = element(root, "g", id="objects")
    labels = element(root, "g", id="labels")
    texts = list(fig.get("texts", []))
    boxes, stages = {}, []
    for i, item in enumerate(fig["nodes"]):
        nid, stage, box = item["id"], item["stage"], item["box"]
        require(nid and nid not in boxes, f"duplicate/empty node id {nid}")
        check_box(box, size)
        stages.append(stage)
        boxes[nid] = box
        key = sm[stage]
        g = element(nodes, "g", id=f"node-{i}", data_node=nid, data_asset=key, data_stage=stage,
                    data_source_sha256=plan["assets"][key]["sha256"])
        element(g, "title").text = item.get("label", stage)
        put_asset(g, plan["assets"][key], raw[key], box, f"n{i}-")
        if item.get("label"):
            texts.append({"text": item["label"], "role": "label", "for": nid,
                          "at": item.get("at", [center(box)[0], box[1]+box[3]+style.get("label_offset", 24)])})
    expect = fig["expect"]
    counts = expect["counts"]
    require(all(type(v) is int and v >= 0 for v in counts.values()), "counts must be nonnegative integers")
    wanted = {k: v for k, v in counts.items() if v}
    require(dict(Counter(stages)) == wanted, f"stage counts {dict(Counter(stages))}")
    if "bindings" in expect:
        require(expect["bindings"] == dict(zip(boxes, stages)), "node-to-stage mismatch")
    if "labels" in expect:
        require(expect["labels"] == {t["for"]:t["text"] for t in texts if "for" in t},
                "node label mismatch")
    if "assets" in expect:
        require(expect["assets"] == {n["id"]:sm[n["stage"]] for n in fig["nodes"]},
                "wrong node asset")
    direction = expect.get("direction", "free")
    if direction != "free":
        axis, sign = {"LR": (0,1), "RL": (0,-1), "TB": (1,1), "BT": (1,-1)}[direction]
        order = expect.get("order", list(boxes))
        require(len(order) == len(boxes) and set(order) == set(boxes), "order must cover every node once")
        positions = [sign*center(boxes[k])[axis] for k in order]
        require(all(a < b for a, b in zip(positions, positions[1:])), "wrong node orientation")
    pairs = [[rec["from"], rec["to"]] for rec in fig["edges"]]
    if "links" in expect:
        require(sorted(pairs) == sorted(expect["links"]), "missing, extra or reversed link")
    if "arrows" in expect:
        arrows = [p for p,e in zip(pairs,fig["edges"])
                  if e.get("arrow",True) and style["lines"][e.get("role","main")]["head"]>0]
        require(sorted(arrows)==sorted(expect["arrows"]),"wrong arrow set")
    for i, rec in enumerate(fig["edges"]):
        rule = style["lines"][rec.get("role", "main")]
        edge(edges, rec, boxes, rule, i, size)
    if "texts" in expect:
        require(Counter(expect["texts"]) == Counter(t["text"] for t in texts), "label mismatch")
    for i, item in enumerate(texts):
        role = item["role"]
        rule = style["type"][role]
        x, y = item["at"]
        require(0 <= x <= w and 0 < y <= h, f"text anchor outside canvas {item}")
        obj = element(labels, "text", id=f"text-{i}", data_role=role, x=x, y=y,
                      font_family=rule.get("font", style["font"]), font_size=rule["size"],
                      font_weight=rule["weight"], fill=rule["color"], text_anchor=item.get("anchor", "middle"))
        obj.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        if "for" in item:
            require(item["for"] in boxes, "unbound node label")
            obj.set("data-label-for",item["for"])
        obj.text = item["text"]
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def preview(src, dest):
    import shutil
    import subprocess
    if shutil.which("inkscape"):
        subprocess.run(["inkscape", str(src), "--export-filename=" + str(dest)], check=True)
    elif shutil.which("rsvg-convert"):
        subprocess.run(["rsvg-convert", "-o", str(dest), str(src)], check=True)
    else:
        try:
            import resvg_py
        except ImportError:
            import cairosvg
            cairosvg.svg2png(url=str(src), write_to=str(dest))
        else:
            dest.write_bytes(resvg_py.svg_to_bytes(svg_path=str(src)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--assets", type=Path, help="asset root, defaults to plan directory")
    parser.add_argument("--out", type=Path, required=True, help="use a clean work directory")
    parser.add_argument("--only", nargs="+", help="emit these figure IDs only")
    parser.add_argument("--previous", type=Path, help="check inherited rules against frozen plan")
    parser.add_argument("--png", action="store_true")
    parser.add_argument("--portable",action="store_true",help="copy versioned asset bytes into an isolated build")
    args = parser.parse_args()
    plan = read_json(args.plan)
    selected = [f for f in plan["figures"] if not args.only or f["id"] in args.only]
    needed = {plan["stage_map"][n["stage"]] for f in selected for n in f["nodes"]}
    needed.update(layer["asset"] for f in selected for layer in f.get("layers", []))
    raw = load_assets(plan, (args.assets or args.plan.parent).resolve(), needed)
    if args.previous:
        prior = read_json(args.previous)
        require(prior["style"] == plan["style"], "style drift")
        if args.only:
            current = {f["id"]: f for f in plan["figures"]}
            for f in prior["figures"]:
                if f["id"] not in args.only:
                    require(current.get(f["id"]) == f, f"{f['id']}: non-target figure changed")
        for stage, key in prior["stage_map"].items():
            require(plan["stage_map"].get(stage) == key and
                    prior["assets"][key]["sha256"] == plan["assets"][key]["sha256"],
                    f"{stage}: mapping or content changed")
    built = {}
    seen = set()
    for fig in plan["figures"]:
        name = fig["id"]
        require(re.fullmatch(r"[\w-][\w.-]*", name) and name.casefold() not in seen,
                f"unsafe or repeated figure id {name}")
        seen.add(name.casefold())
        if not args.only or name in args.only:
            built[name] = draw(plan, fig, raw)
    require(built and (not args.only or set(args.only) == set(built)), "missing requested figure")
    d = args.out
    d.mkdir(parents=True, exist_ok=True)
    require((d / "series.json").resolve() != args.plan.resolve(), "use a separate output directory")
    if args.portable:
        require(set(raw)==set(plan["assets"]), "portable export requires all assets")
        lib=d/"assets"
        require(not lib.is_symlink(),"asset folder cannot be a symlink")
        lib.mkdir(exist_ok=True)
        for key,meta in plan["assets"].items():
            ext=Path(meta["file"]).suffix.lower()
            require(ext in (".svg",".png",".jpg",".jpeg"),"unsupported asset suffix")
            dest=lib/(meta["sha256"]+ext)
            require(not dest.is_symlink() and (not dest.exists() or dest.read_bytes()==raw[key]),"asset collision")
            if not dest.exists():
                dest.write_bytes(raw[key])
            meta.setdefault("original_file",meta["file"])
            meta["file"]="assets/"+dest.name
    for name, data in built.items():
        src = d / (name+".svg")
        src.write_bytes(data)
        if args.png:
            preview(src, d / (name+".png"))
        print(name, "SVG sha256", sha256(data).hexdigest())
    (d / "series.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False, allow_nan=False)+"\n",
                                   encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, ImportError, ET.ParseError) as exc:
        raise SystemExit(f"compose: {type(exc).__name__}: {exc}")
