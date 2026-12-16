"""Read-back audit for series artwork. Expected SVGs must come from the frozen
inputs and approved edits, never from the files being checked. Always review
the input→output pairing, especially warnings, semantic exceptions and fonts.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from compose import preview
from geometry import frames
from inspect_case import elements, tag, text

try:
    from PIL import Image, ImageChops, ImageDraw, ImageColor, ImageStat
    from proof import document, isolate, padded, diff, pixels, SUPPORT
except (ImportError, SystemExit):
    Image = None

_fast = None
if not (shutil.which("inkscape") or shutil.which("rsvg-convert")):
    try:
        from resvg_py import svg_to_bytes as _fast
    except ImportError:
        pass

# Cache only thumbnails and summaries of identical, validated SVG bytes during
# one command. Never trust cached metrics or a PNG from a prior command.
_views = {}


def _read(path):
    if Image is not None:
        return document(path)
    raw = path.read_text("utf-8-sig")
    if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("DTD/entity declarations unsupported")
    root = ET.fromstring(raw)
    if tag(root) != "svg":
        raise ValueError("not SVG")
    return root


def _compare(a, b, report):
    """Ordered DOM comparison also covers unmarked drawables, inherited
    attributes, clip definitions, paint order and changes hidden by other ink."""
    err = report["errors"]
    for root, key in ((a, "expected"), (b, "actual")):
        report["metrics"][key] = dict(Counter(map(tag, root.iter())))
    if report["metrics"]["actual"] != report["metrics"]["expected"]:
        err.append("element inventory changed; restore missing or extra objects from the source plan")
    changed = []
    for i, (p, q) in enumerate(zip(a.iter(), b.iter())):
        loc = q.get("id") or f"{tag(q)}[{i}]"
        if p.tag != q.tag:
            changed.append(f"{loc}: expected {tag(p)}, found {tag(q)}")
            continue
        if p.attrib != q.attrib:
            keys = sorted(k.split('}')[-1] for k in set(p.attrib)|set(q.attrib) if p.get(k) != q.get(k))
            changed.append(f"{loc}: check {', '.join(keys[:6])}")
        if len(p) != len(q):
            changed.append(f"{loc}: child count {len(q)}, expected {len(p)}")
        if tag(p) in ("text", "tspan", "textPath", "title", "desc", "style"):
            if p.text != q.text or [n.tail for n in p] != [n.tail for n in q]:
                changed.append(f"{loc}: text, units or stylesheet changed")
    if changed:
        err.append("differs from approved rebuild → " + " | ".join(changed[:6]))
    report["metrics"]["dom_differences"] = len(changed)


def _render(root, folder, *, full=False):
    # Same backend and options as the exported preview. Avoid stale temp files.
    if not full and _fast:
        # In-memory isolated samples. Keep fonts for text, links or any
        # definition containing type that might participate in the view.
        xml = ET.tostring(root,encoding="unicode")
        raw = _fast(svg_string=xml, skip_system_fonts="text" not in xml)
        with Image.open(BytesIO(raw), formats=["PNG"]) as im:
            return im.convert("RGBA")
    src, png = folder/"layer.svg", folder/"layer.png"
    ET.ElementTree(root).write(src, encoding="utf-8", xml_declaration=True)
    png.unlink(missing_ok=True)
    preview(src, png)
    with Image.open(png, formats=["PNG"]) as im:
        return im.convert("RGBA")


def _dominant(im):
    """Fill proxy from the more opaque part of *isolated* ink, excluding the page."""
    mask = im.getchannel("A").point(lambda x: 255 if x > 208 else 0)
    if not mask.getbbox():
        return None
    rg = im.convert("RGB")
    rg.paste((0, 0, 0), mask=ImageChops.invert(mask))
    counts = rg.getcolors(65536)
    if not counts:
        return None
    counts = [(n-(mask.histogram()[0] if c == (0, 0, 0) else 0), c) for n, c in counts]
    return "#%02X%02X%02X" % max(counts)[1]


def _num(s):
    try:
        n = float(str(s).strip().lower().removesuffix("px"))
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _ancestor(n, parent, key):
    while n is not None:
        if n.get(key):
            return n.get(key)
        n = parent.get(n)
    return ""


def _choose(root):
    """Select outermost, independent layer groups only. Exclude internal
    outlines of icons and defs. Glyph and edge tags are hints, never an
    exhaustive object count; _compare inspects the entire DOM."""
    parent = {e: p for p in root.iter() for e in p}
    skip = set()
    roles = defaultdict(list)
    for n, i, _, style, hidden in elements(root):
        if n in skip:
            continue
        if hidden or tag(n) in SUPPORT:
            skip.update(n.iter())
            continue
        if tag(n) == "text" and text(n).strip():
            kind = "label"
        elif n.get("data-asset") or n.get("data-role") == "icon":
            kind = "icon"
        elif ((n.get("data-from") and n.get("data-to")) or
              (n.get("data-source") and n.get("data-target")) or
              n.get("data-role") in {"arrow", "shaft", "tip", "connector", "edge"} or
              (tag(n) in {"path", "polyline", "line"} and
               any(style.get(k, "none") != "none" for k in ("marker-start", "marker-end")))):
            kind = "edge"
        else:
            continue
        if kind != "label" and any(tag(c) == "text" for c in n.iter()):
            continue
        roles[kind].append((i, n, style))
        skip.update(n.iter())
    return parent, roles


def _measure(root, folder, im, report):
    warn, err = report["warnings"], report["errors"]
    w, h = im.size
    meta = report["metrics"]
    meta["size"] = [w, h]
    parent, by_role = _choose(root)
    layers, probes, tiles = [], [], {}
    meta.update(layers=layers, probes=probes, available={k:len(v) for k,v in by_role.items()})
    matrices = frames(root)
    declarations = {n:s for n,_,_,s,_ in elements(root)}
    labels = []
    glyphs = []
    # Bound runtime for dense figures or unusually large panels. State actual
    # coverage; the whole-file structural and rendered checks are never sampled.
    divisor = max(1, math.ceil(w*h/3500000))
    for kind, limit in (("label", 32), ("icon", 18), ("edge", 22)):
        choices = by_role[kind]
        limit = max(1, limit//divisor)
        if len(choices) > limit:
            warn.append(f"{kind}: inspected {limit}/{len(choices)} layers; inspect remaining layers visually")
            choices = [choices[i*len(choices)//limit] for i in range(limit)]
        for index, (i, n, style) in enumerate(choices):
            name = n.get("id") or f"{tag(n)}[{i}]"
            attrs = dict(id=name, kind=kind, role=n.get("data-role", ""),
                         stage=_ancestor(n, parent, "data-stage"),
                         variant=_ancestor(n, parent, "data-variant") or _ancestor(n, parent, "data-state"),
                         asset=n.get("data-asset", ""), source=n.get("data-source-sha256", ""))
            if kind == "label":
                attrs.update(label=text(n), owner=n.get("data-label-for", ""),
                             font=style.get("font-family", ""), weight=style.get("font-weight", ""))
                size = _num(style.get("font-size"))
                m = matrices.get(n)
                if size is not None and m:
                    attrs["size_user"] = round(size*math.hypot(m[2],m[3]), 3)
            if kind == "icon":
                viewport = next((c for c in n.iter() if tag(c) in {"svg","image","use"}), None)
                if viewport is not None:
                    m = matrices.get(viewport)
                    vw,vh = _num(viewport.get("width")), _num(viewport.get("height"))
                    if m and vw and vh:
                        attrs["box_user"] = [round(vw*math.hypot(m[0],m[1]),3),
                                             round(vh*math.hypot(m[2],m[3]),3)]
            if kind == "edge":
                attrs.update(start=n.get("data-from") or n.get("data-source", ""),
                             end=n.get("data-to") or n.get("data-target", ""))
                shaft = next((c for c in n.iter() if tag(c) in {"line","path","polyline"}
                              and declarations[c].get("stroke","none") != "none"), n)
                width = _num(declarations[shaft].get("stroke-width",1))
                m = matrices.get(shaft)
                if width and m and declarations[shaft].get("stroke","none") != "none":
                    attrs["stroke_user"] = round(width*math.sqrt(abs(m[0]*m[3]-m[1]*m[2])),3)
            layers.append(attrs)
            solo = deepcopy(root)
            isolate(solo, list(solo.iter())[i])
            margin = padded(solo, w, h)
            sample = _render(solo, folder)
            alpha = sample.getchannel("A")
            bounds = alpha.getbbox()
            if not bounds:
                warn.append(f"{name}: no visible ink; inspect font, fill, transform and clipping")
                continue
            box = attrs["bounds"] = [p-margin for p in bounds]
            if min(box[0],box[1],w-box[2],h-box[3]) < 0:
                (err if kind == "label" else warn).append(f"{name}: {kind} ink outside canvas {box}; check placement")
            if not margin:
                meta["untested_overflow"] = True
            sample = sample.crop((margin, margin, margin+w, margin+h))
            mask = sample.getchannel("A")
            bb = mask.getbbox()
            if not bb:
                err.append(f"{name}: wholly outside canvas")
                continue
            crop = sample.crop(bb)
            tile = crop.getchannel("A").point(lambda x: 255 if x >= 64 else 0)
            count = pixels(tile)
            attrs.update(ink=count, color=_dominant(crop), extent=list(crop.size))
            if not count:
                warn.append(f"{name}: extremely faint ink")
            if kind in {"label","icon"} and all(lo==hi for lo,hi in im.crop(bb).getextrema()):
                warn.append(f"{name}: flat final crop despite isolated ink; check contrast, occlusion or masking")
            if kind == "icon":
                glyphs.append((attrs, {name, _ancestor(n,parent,"data-node")}))
                crop.thumbnail((100,100))
                tiles[name] = crop
            for other, prev, ptile, pcount in labels:
                left, top = max(bb[0],prev[0]), max(bb[1],prev[1])
                right, bottom = min(bb[2],prev[2]), min(bb[3],prev[3])
                if right <= left or bottom <= top:
                    continue
                def part(t, b):
                    return t.crop((left-b[0],top-b[1],right-b[0],bottom-b[1]))
                common = pixels(ImageChops.darker(part(tile,bb),part(ptile,prev)))
                if common >= 3:
                    severe = kind == "label" and common >= .05*min(count,pcount)
                    (err if severe else warn).append(
                        f"{name} and {other}: {common} shared ink pixels; check overlap or intentional overlays")
            if kind == "label":
                labels.append((name,bb,tile,count))
            # Move one independent instance of each kind. The permitted mask
            # uses the actual viewport (padding may alter percentage units).
            if index == 0:
                moved = deepcopy(root)
                e = list(moved.iter())[i]
                operation = "translate"
                if kind == "label" and (e.text or "").strip():
                    e.text = re.sub(r"\S", lambda a:"W" if a[0]!="W" else "i", e.text, count=1)
                    operation = "change glyph"
                else:
                    e.set("transform","translate(3 4) "+e.get("transform",""))
                changed = diff(im, _render(moved, folder))
                isolate(moved, e)
                before = deepcopy(root)
                isolate(before, list(before.iter())[i])
                permitted = ImageChops.lighter(_render(before,folder).getchannel("A"),
                                              _render(moved,folder).getchannel("A"))
                outside = ImageChops.subtract(changed, permitted.point(lambda x:255 if x else 0))
                probes.append(dict(id=name, operation=operation, changed=pixels(changed), outside=pixels(outside)))
                if not changed.getbbox() or outside.getbbox():
                    warn.append(f"{name}: local {operation} failed or affects other ink; check shared references")
    if meta.get("untested_overflow"):
        warn.append("relative layout or noncongruent viewBox; inspect actual edges for clipping")
    for entry in layers:
        if not entry.get("owner") or not entry.get("bounds") or len(glyphs)<2:
            continue
        def center(b):
            return (b[0]+b[2])/2, (b[1]+b[3])/2
        p = center(entry["bounds"])
        ranking = sorted((math.dist(p,center(g["bounds"])),g["id"],ids) for g,ids in glyphs)
        owned = [d for d,_,ids in ranking if entry["owner"] in ids]
        if owned and min(owned) > ranking[0][0]*1.5 + 8:
            warn.append(f"{entry['id']}: closer to {ranking[0][1]} than {entry['owner']}; confirm label binding")
    thumb = im.copy()
    thumb.thumbnail((468,330))
    return thumb,tiles


def _fresh():
    return {"errors":[], "warnings":[], "metrics":{}}


def _bounds_check(root):
    # Never invoke a renderer on obviously excessive explicit canvases.
    wh = [_num(root.get(k)) for k in ("width","height")]
    if all(x is not None for x in wh) and (min(wh)<=0 or max(wh)>24000 or math.prod(wh)>80000000):
        raise ValueError("check canvas dimensions and resource budget before rendering")


def _one(expected, actual, png, work):
    r = _fresh()
    meta = r["metrics"]
    try:
        root = _read(actual)
        _bounds_check(root)
        digest = meta["svg_sha256"] = sha256(actual.read_bytes()).hexdigest()
        if expected is not None:
            ref = _read(expected)
            _bounds_check(ref)
            if expected.samefile(actual):
                r["warnings"].append("same file supplied as reference; no independent comparison")
            _compare(ref, root, r)
        if not Image:
            r["warnings"].append("Pillow unavailable; only XML compared. Inspect rendering and PNG independently")
            return r
        work.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=work, prefix="audit-") as d:
            tmp = Path(d)
            image = _render(root,tmp,full=True)
            if not image.getchannel("A").getbbox() or all(a==b for a,b in image.getextrema()):
                r["errors"].append("blank or uniform panel")
            if expected is not None:
                ref_img = _render(ref,tmp,full=True)
                changed = diff(image,ref_img)
                meta["vs_expected"] = dict(pixels=pixels(changed),bounds=changed.getbbox())
                if changed.getbbox():
                    r["errors"].append(f"visible change vs approved rebuild at {changed.getbbox()}")
            if png is not None:
                with Image.open(png, formats=["PNG"]) as dest:
                    delta = diff(image,dest.convert("RGBA"))
                meta["vs_png"] = dict(pixels=pixels(delta),max_delta=delta.getextrema()[1])
                if delta.getbbox():
                    r["errors"].append(f"preview differs at {pixels(delta)} pixels; regenerate PNG with same backend")
            if not r["errors"]:
                thumb, chips = _measure(root,tmp,image,r)
                corners = [image.getpixel((x,y)) for x in (0,image.width-1) for y in (0,image.height-1)]
                meta["corner_rgba"] = Counter(corners).most_common(1)[0][0]
                if len(_views)>=24:
                    _views.pop(next(iter(_views)))
                _views[digest] = meta,thumb,chips,tuple(r["errors"]),tuple(r["warnings"])
    except ImportError as exc:
        r["warnings"].append(f"render check incomplete ({exc}); use another renderer, inspect independently")
    except Exception as exc:
        r["errors"].append(f"{actual.name}: {type(exc).__name__} {exc}")
    return r


def check(expected, actual, png, work):
    """Verify approved rebuild versus delivered SVG and optional native-size PNG."""
    return _one(Path(expected), Path(actual), Path(png) if png is not None else None, Path(work))


def _first_family(family):
    return str(family).split(",")[0].strip().strip('"\'').casefold()


def _color(s):
    try:
        return ImageColor.getrgb(str(s))[:3]
    except (TypeError,ValueError):
        return None


def _drift(a,b):
    return a and b and max(abs(x-y) for x,y in zip(a,b)) > 3


def _targets(name, meta, style, warnings, fonts, groups, chips, number):
    back = meta.get("corner_rgba")
    if back and back[3]==255 and _drift(back[:3],_color(style.get("background"))):
        warnings.append(f"{name}: corner color {back[:3]} differs from background target; inspect margins")
    for row in meta["layers"]:
        kind, role = row["kind"], row["role"]
        loc = name+"#"+row["id"]
        ink = _color(row.get("color"))
        if kind == "label" and row.get("ink"):
            font = _first_family(row["font"])
            requested = _first_family(style.get("font",""))
            size, wanted = row.get("size_user"),_num(style.get("text_size_px"))
            if role in {"", "label", "node", "body", "caption"}:
                if font and requested and font!=requested:
                    warnings.append(f"{loc}: font {font}, requested {requested}; inspect CSS and fallback")
                if size and wanted and abs(size-wanted) > .05:
                    warnings.append(f"{loc}: transformed size {size}, requested {wanted:g}; inspect label scale")
                weights = {"normal":"400","bold":"700"}
                want_weight = str(style.get("text_weight",""))
                weight = row.get("weight") or "400"
                if want_weight and weights.get(weight,weight) != weights.get(want_weight,want_weight):
                    warnings.append(f"{loc}: font weight {weight}, requested {want_weight}")
                if _drift(ink,_color(style.get("text_fill"))):
                    warnings.append(f"{loc}: rendered fill {row['color']}, target {style['text_fill']}")
                key = (role,row["variant"])
                fonts[key].append((loc,font,size,row["weight"],row.get("color")))
        if kind == "edge":
            if _drift(ink,_color(style.get("arrow_fill"))):
                warnings.append(f"{loc}: connector ink {row['color']}, target {style['arrow_fill']}")
            got, want = row.get("stroke_user"),_num(style.get("shaft_width"))
            if got and want and abs(got-want) > .05:
                warnings.append(f"{loc}: transformed stroke {got:g}, target {want:g}; check scaling")
        if kind=="icon" and row["id"] in chips:
            box, want = row.get("box_user"),style.get("icon_box_px")
            if box and isinstance(want,(tuple,list)) and len(want)==2 and all(_num(x) for x in want):
                if any(abs(x-_num(y))>.1 for x,y in zip(box,want)):
                    warnings.append(f"{loc}: transformed viewport {box}, requested {want}; inspect fit")
            key = (row.get("stage") or row.get("asset"),row.get("variant",""))
            if key[0]:
                groups[key].append((loc,row,chips[row["id"]],number))


def _thumbnail_mask(chip):
    # White-on-black alpha, aspect preserving. Only a drift hint: it does not
    # prove scientific identity and must not hide intentionally distinct states.
    a = chip.getchannel("A").resize((44,44))
    return a


def _series_checks(fonts,groups,r):
    warn = r["warnings"]
    for (role,variant),rows in fonts.items():
        if len(rows)<2:
            continue
        for j,k in enumerate(("font","size","weight","ink"),1):
            vals = defaultdict(list)
            for row in rows:
                if row[j] not in (None,""):
                    vals[row[j]].append(row[0])
            if len(vals)>1:
                examples = ", ".join(f"{k0} at {where[0]}" for k0,where in list(vals.items())[:4])
                warn.append(f"{role or 'text'} {k} varies: {examples}; check role exceptions")
    rows = []
    for (stage,variant),instances in groups.items():
        loc0, first, chip0, _ = instances[0]
        mask0 = _thumbnail_mask(chip0)
        summary = dict(stage=stage,variant=variant,instances=[])
        rows.append(summary)
        for loc,row,chip,number in instances:
            drift = ImageStat.Stat(ImageChops.difference(mask0,_thumbnail_mask(chip))).mean[0]/255
            scale = math.hypot(*row["extent"])/math.hypot(*first["extent"])
            ratio = row["ink"]/first["ink"] if first["ink"] else None
            summary["instances"].append(dict(panel=number, target=row["id"], ink_px=row["ink"],
                rendered_bounds=row["bounds"],dominant_ink=row["color"],extent_ratio=round(scale,3),
                silhouette_delta=round(drift,3)))
            reasons = []
            if first["source"] and row["source"] and first["source"]!=row["source"]:
                reasons.append("source digest")
            if abs(1-scale)>.12 or (ratio is not None and abs(1-ratio)>.28):
                reasons.append("visible size/ink area")
            if drift>.12:
                reasons.append("silhouette")
            if _drift(_color(row["color"]),_color(first["color"])):
                reasons.append("dominant ink")
            if reasons:
                warn.append(f"{loc} vs {loc0} ({stage}): check {', '.join(reasons)}, orientation and approved state")
    r["metrics"]["stage_rows"] = rows


def _sheet(panels, groups, dest):
    width = 1024
    strips = [vs for vs in groups.values() if len(vs)>1][:24]
    nrows = (len(panels)+1)//2
    sheet = Image.new("RGB", (width, 44+386*nrows+140*len(strips)), "#EFF3F7")
    draw = ImageDraw.Draw(sheet)
    dark = "#163753"
    draw.rectangle((0,0,width,39), fill=dark)
    draw.text((18,13),"SERIES    /    Panels in delivery order     +     Same-stage crops (see metrics for roles)",fill="white")
    for i,(name,thumb) in enumerate(panels):
        x,y = 12+504*(i%2), 52+386*(i//2)
        draw.rectangle((x,y,x+495,y+374), fill="white")
        safe = name.encode("ascii","replace").decode("ascii")
        draw.text((x+12,y+10),f"{i+1:02d}   {safe[:58]}", fill=dark)
        sheet.paste(thumb,(x+(496-thumb.width)//2,y+32+(334-thumb.height)//2),thumb)
    for i,entries in enumerate(strips):
        y = 50+386*nrows+140*i
        draw.rectangle((12,y,1011,y+128),fill="white")
        draw.text((24,y+56),f"Role {i+1:02d}",fill=dark)
        for j,(_,_,chip,num) in enumerate(entries[:8]):
            x = 92+114*j
            draw.text((x+30,y+6),f"Panel {num}",fill=dark)
            sheet.paste(chip,(x+(106-chip.width)//2,y+22+(100-chip.height)//2),chip)
        if len(entries)>8:
            draw.text((24,y+74),f"8/{len(entries)}",fill=dark)
    sheet.save(dest)


def series(files,style,work):
    """Compare the shipped SVGs to explicit role targets and each other.
    Warnings are triage signals, never permission to overwrite scientific data.
    """
    r = _fresh()
    work = Path(work)
    fonts, groups, panels = defaultdict(list), defaultdict(list), []
    if not Image:
        r["warnings"].append("no Pillow; no series render or contact sheet")
        return r
    try:
        from matching import styles
        target = styles(style)
        if isinstance(style.get("print"),dict):
            # Column-aware targets are checked in style-audit and print-review.
            if "arrow_pt" in style["print"]: target.pop("shaft_width",None)
            if "font_pt" in style["print"]: target.pop("text_size_px",None)
    except (ImportError,TypeError,ValueError,AttributeError):
        target = style
    for file in files:
        f = Path(file)
        try:
            key = sha256(f.read_bytes()).hexdigest()
            cached = key in _views
            if not cached:
                result = _one(None, f, None, work)
                for k in ("errors","warnings"):
                    r[k].extend(f"{f.name}: {issue}" for issue in result[k])
                if key not in _views:
                    r["warnings"].append(f"{f.name}: profile unavailable, inspect this panel manually")
                    continue
            meta, thumb, chips, errors, warnings = _views[key]
            if cached:
                r["errors"].extend(f"{f.name}: {msg}" for msg in errors)
                r["warnings"].extend(f"{f.name}: {msg}" for msg in warnings
                                     if not msg.startswith("same file supplied"))
            panels.append((f.name,thumb))
            _targets(f.name,meta,target,r["warnings"],fonts,groups,chips,len(panels))
        except Exception as exc:
            r["errors"].append(f"{f.name}: {type(exc).__name__} {exc}")
    r["metrics"]["panels"] = [name for name,_ in panels]
    if isinstance(style.get('print'),dict) and 'font_pt' in style['print']:
        # Compare physical sizes in print_proof instead of testing equality in SVG space.
        fonts={key:[(row[0],row[1],None,*row[3:]) for row in values] for key,values in fonts.items()}
    _series_checks(fonts,groups,r)
    for i,row in enumerate([row for row in r["metrics"]["stage_rows"] if len(row["instances"])>1][:24]):
        row["strip"] = i+1
    if not groups:
        r["warnings"].append("no marked glyphs measured; visually compare corresponding objects against the input")
    if panels:
        work.mkdir(parents=True,exist_ok=True)
        _sheet(panels, groups, work/"contact.png")
        r["metrics"]["contact"] = "contact.png"
    return r
