"""Advisory print-size review. Read SVG declarations and existing PNGs offline.

No SVG rendering, external references, or edits. Absolute sizes are estimates
at the stated width. Check the final PDF and journal-specific rules separately.
"""
import math
from pathlib import Path
import re
from statistics import median
import xml.etree.ElementTree as ET

from geometry import I, NUM, matrix, mul, nums, xy
from inspect_case import css, tag

try:
    from PIL import Image, ImageColor, ImageDraw, ImageFont
except ImportError:
    Image = None


PT_MM = 72 / 25.4
UNIT = {"": 1, "px": 1, "pt": 96/72, "pc": 16, "mm": 96/25.4, "cm": 96/2.54, "in": 96}
SHAPES = {"line", "path", "rect", "polygon", "polyline", "circle", "ellipse"}
SKIP = {"defs", "symbol", "marker", "clipPath", "mask", "pattern", "metadata", "title", "desc"}
INHERIT = ("visibility", "fill", "stroke", "fill-opacity", "stroke-opacity", "color",
           "stroke-width", "data-role", "baseline-shift")


def _length(value, base=None):
    m = re.fullmatch(f"({NUM})([a-z%]*)", str(value).strip().lower())
    if m:
        k = UNIT.get(m[2])
        if base is not None and m[2] in ("%", "em"):
            k = base * (.01 if m[2] == "%" else 1)
        if k is not None and math.isfinite(float(m[1]) * k):
            return float(m[1]) * k
    raise ValueError("unknown length")


def _viewport(node, root, width_pt, aspect):
    box = nums(node.get("viewBox", ""))
    if box:
        x, y, w, h = box
        if min(w, h) <= 0:
            raise ValueError()
    if node is root:
        if not box:
            s = width_pt / _length(node.get("width"))
            return (s, 0, 0, s, 0, 0)
        if not aspect:
            try:
                aspect = _length(node.get("height")) / _length(node.get("width"))
            except ValueError:
                aspect = h / w
        left = top = 0
        W, H = width_pt, width_pt * aspect
    else:
        left, top = [_length(node.get(k, 0)) for k in ("x", "y")]
        if not box:
            return (1, 0, 0, 1, left, top)
        W, H = [_length(node.get(k)) for k in ("width", "height")]
    sx, sy = W / w, H / h
    fit = node.get("preserveAspectRatio", "xMidYMid meet")
    if "none" not in fit:
        sx = sy = (max if "slice" in fit else min)(sx, sy)
        left += (W-w*sx) * (0 if "xMin" in fit else 1 if "xMax" in fit else .5)
        top += (H-h*sy) * (0 if "YMin" in fit else 1 if "YMax" in fit else .5)
    return (sx, 0, 0, sy, left-x*sx, top-y*sy)


def _gray_text(im, node, frame, style, scale):
    """Estimate grayscale ink difference from the modal gray near the anchor."""
    if not im or not frame or style.get("stroke", "none") != "none":
        return None
    try:
        fill = style.get("fill", "black")
        if fill.lower() == "currentcolor":
            fill = style.get("color", "black")
        r, g, b, a = ImageColor.getcolor(fill, "RGBA")
        x, y = xy(frame, _length(node.get("x")), _length(node.get("y")))
        x, y = round(x*scale), round(y*scale)
        d = max(4, round(6*scale))
        box = (max(0, x-d), max(0, y-d), min(im.width, x+d), min(im.height, y+d))
        hist = im.crop(box).histogram()
        if max(hist) < .25 * d * d:
            return None
        bg = hist.index(max(hist))
        opacity = style["alpha"] * _length(style.get("fill-opacity", 1), 1) * a / 255
        return round(abs(.299*r + .587*g + .114*b - bg) * opacity)
    except (ValueError, OverflowError):
        return None


def _sample_icon(row, im, frame, box, scale):
    if not frame or not box:
        return
    x, y, w, h = map(float, box)
    a, b, c, d, _, _ = frame
    short = min(math.hypot(a,b)*w, math.hypot(c,d)*h)
    if short <= 0 or not math.isfinite(short):
        return
    row["short_side_pt"] = round(short, 3)
    if im is None or min(abs(a)+abs(d), abs(b)+abs(c)) > 1e-6:
        return
    X, Y = zip(xy(frame,x,y), xy(frame,x+w,y+h))
    l,t,r,b = [round(v*scale) for v in (min(X),min(Y),max(X),max(Y))]
    if min(r-l,b-t)<12 or min(l,t)<0 or r>im.width or b>im.height:
        return
    chip = im.resize((48,48), Image.Resampling.BILINEAR, (l,t,r,b))
    px = sorted(chip.tobytes())
    row["gray_span_98pct"] = px[-24] - px[23]
    # Edge occupancy vs. the halo around this slot. Works also on raster icons.
    if 0 < min(l,t) and r < im.width and b < im.height:
        bg = median(im.getpixel((i,j)) for i in (l-1,r) for j in (t-1,b))
        ring = [chip.getpixel(p) for i in range(6,42) for p in ((i,2),(i,45),(2,i),(45,i))]
        fraction = sum(abs(v-bg) >= 9 for v in ring) / len(ring)
        row["border_coverage"] = round(fraction, 2)
        row["backplate"] = "likely" if fraction > .85 else "unlikely" if fraction < .25 else "unclear"


def _profile(item, fig, gray, warn):
    data = Path(item["svg"]).read_text("utf-8-sig")
    if re.search(r"<!DOCTYPE|<!ENTITY", data, re.I):
        raise ValueError("DTD or entities")
    root = ET.fromstring(data)
    if tag(root) != "svg":
        raise ValueError("expected SVG")
    width = fig["width_mm"] * PT_MM
    scale = gray.width / width if gray else 0
    slots = {s["target"]:s for s in item.get("slots", [])}
    notes = set()
    if any(tag(e) == "style" for e in root.iter()):
        notes.add("stylesheet cascade omitted")
    texts, icons = fig["texts"], fig["icons"]
    # Iterative walk so a deeply grouped SVG cannot exhaust Python recursion.
    stack = [(root, I, {"font":16, "alpha":1}, None)]
    while stack:
        node, parent, above, icon = stack.pop()
        kind = tag(node)
        if kind in SKIP:
            continue
        own = {**node.attrib, **css(node.attrib)}
        if own.get("display") == "none":
            continue
        style = above.copy()
        for k in INHERIT:
            if k in own and own[k] != "inherit":
                style[k] = own[k]
        try:
            style["alpha"] *= _length(own.get("opacity",1),1)
        except ValueError:
            notes.add("complex opacity")
        if style["alpha"] <= 0:
            continue
        if "font" in own:
            style["font"] = None
        if own.get("font-size","inherit") != "inherit":
            try:
                style["font"] = _length(own["font-size"], above["font"])
            except ValueError:
                style["font"] = None
        ident = node.get("id")
        try:
            m = mul(parent, matrix(node.get("transform",""))) if parent else None
            if own.get("transform") != node.get("transform") or "transform-origin" in own:
                raise ValueError()
            if m and kind == "svg":
                m = mul(m, _viewport(node, root, width, gray.height/gray.width if gray else None))
            if m and not all(math.isfinite(n) for n in m):
                raise ValueError()
        except (ValueError, ZeroDivisionError, OverflowError):
            notes.add(f"{ident or kind} unresolved transform or viewport")
            m = None
        if ident in slots or (not icon and node.get("data-asset") and ident):
            slot = slots.get(ident,{})
            icon = dict(target=ident, stage=slot.get("stage") or node.get("data-stage","?"),
                        vector=0, raster=0, strokes=[])
            icons.append(icon)
            _sample_icon(icon, gray, m, slot.get("box"), scale)
        stack.extend((e,m,style,icon) for e in reversed(node))
        if style.get("visibility") in ("hidden","collapse"):
            continue
        if kind in ("use","foreignObject","textPath"):
            notes.add(f"check {kind} manually")
        if kind in ("text","tspan","textPath"):
            content = " ".join(s.strip() for s in [node.text, *(e.tail for e in node)] if s and s.strip())
            if not content or (style.get("fill")=="none" and style.get("stroke","none")=="none"):
                continue
            role = style.get("data-role","text")
            row = dict(target=ident or f"{kind}[{len(texts)+1}]", role=role, text=content[:60])
            texts.append(row)
            pt = math.hypot(m[2],m[3])*style["font"] if m and style["font"] is not None else None
            if pt is not None and math.isfinite(pt):
                row["pt"] = round(pt,3)
                if role not in ("panel","panel-label","title","heading","superscript","subscript") and (
                    style.get("baseline-shift","baseline") not in ("super","sub") and
                    not 5 <= row["pt"] <= 7):
                    row["outside_5_7pt"] = True
            else:
                notes.add(f"{row['target']} unknown size")
            delta = _gray_text(gray,node,m,style,scale)
            if delta is not None:
                row["gray_delta_est"] = delta
        elif icon and kind == "image":
            icon["raster"] += 1
        elif icon and kind in SHAPES:
            icon["vector"] += 1
            if m and style.get("stroke","none") != "none":
                try:
                    if own.get("vector-effect","none") != "none":
                        raise ValueError()
                    weight = _length(style.get("stroke-width",1))
                    weight *= math.sqrt(abs(m[0]*m[3]-m[1]*m[2]))
                    if weight > 0 and math.isfinite(weight):
                        icon["strokes"].append(weight)
                except ValueError:
                    notes.add(f"{icon['target']} complex stroke")
    for row in icons:
        strokes = row.pop("strokes")
        if strokes:
            row["stroke_pt"] = round(median(strokes),3)
            if row.get("short_side_pt"):
                row["stroke_pct"] = round(100*median(strokes)/row["short_side_pt"],2)
        row["medium"] = ("mixed" if row["vector"] else "raster") if row["raster"] else (
            "vector" if row["vector"] else "unknown")
    missing = slots.keys() - {r["target"] for r in icons}
    if missing:
        notes.add("unmeasured targets " + ", ".join(sorted(missing)[:6]))
    if notes:
        warn("manual SVG review: " + ", ".join(sorted(notes)[:8]))
    for rows, key, limit, message in (
        (texts, "pt", None, "ordinary text outside 5-7 pt"),
        (texts, "gray_delta_est", 55, "weak estimated text/background gray difference (<55/255)"),
        (icons, "gray_span_98pct", 45, "weak icon gray range (<45/255 at 1-99 percentiles)")):
        hits = [f"{r['target']}={r[key]}" for r in rows
                if (r.get(key,255)<limit if limit else r.get("outside_5_7pt"))]
        if hits:
            warn(f"{message} ({len(hits)}): " + ", ".join(hits[:6]))


def _compare(rows, warn):
    def location(pair, key):
        name, r = pair
        return f"{name}#{r['target']} ({r['stage']})={r[key]}"
    for key, skip in (("medium", "unknown"), ("backplate", "unclear")):
        examples = {}
        for name,r in rows:
            if r.get(key,skip) != skip:
                examples.setdefault(r[key], location((name,r), key))
        if len(examples) > 1:
            warn(f"check mixed icon {key}: " + ", ".join(examples.values()))
    for key, threshold, desc in (("stroke_pct",1.8,"stroke (% of short side)"),
                                 ("stroke_pt",2,"stroke at print width (pt; check scaling)")):
        samples = sorted(((n,r) for n,r in rows if r.get(key)), key=lambda pair: pair[1][key])
        if samples and samples[-1][1][key] >= threshold*samples[0][1][key]:
            warn("check median icon " + desc + ": " + location(samples[0],key) + " vs " + location(samples[-1],key))
            break


def _png(path):
    with Image.open(path, formats=["PNG"]) as im:
        if im.width * im.height > 24_000_000:
            raise ValueError("PNG exceeds 24 MP proof budget")
        fg = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(fg, mask=fg.getchannel("A"))
        return bg


def _sheet(page, sheets, work):
    if not page:
        return
    n = len(sheets)+1
    w = max(1520, max(x+tile.width+32 for x,y,tile,fig in page))
    h = max(y+tile.height+32 for x,y,tile,fig in page)
    paper = Image.new("RGB",(w,h),"white")
    draw = ImageDraw.Draw(paper)
    try:
        font = ImageFont.load_default(size=22)
    except TypeError:
        font = ImageFont.load_default()
    dark = "#203444"
    draw.text((32,25), f"PRINT PROOF   /   {n:02d}       Print at 100%     |     * assumed width",
              font=font,fill=dark)
    draw.text((w-275,25), "20 mm", font=font,fill=dark)
    draw.line((w-192,39,w-32,39),fill=dark,width=2)
    for x in range(w-192,w-31,40):
        draw.line((x,31,x,47),fill=dark,width=2)
    draw.line((32,76,w-32,76),fill="#9CAFB9",width=2)
    for x,y,tile,fig in page:
        paper.paste(tile,(x,y))
        draw.rectangle((x-2,y-2,x+tile.width+1,y+tile.height+1),outline="#BAC8D0")
        label = f"{fig['number']:02d}    {fig['width_mm']:g} mm" + ("*" if fig["assumed"] else "")
        if fig["id"].isascii() and fig["id"].isprintable():
            label += "    /    " + fig["id"][:32]
        while label and draw.textlength(label,font=font) > tile.width:
            label = label[:-1]
        draw.text((x,y-38),label,font=font,fill=dark)
        fig.update(sheet=n, sheet_box_px=[x,y,tile.width,tile.height])
    report = dict(page=n,dpi=203.2,figures=[f["id"] for _,_,_,f in page])
    for key, im in (("color",paper),("gray",paper.convert("L"))):
        # Exclusive creation also protects a source PNG if work overlaps its folder.
        idx = n
        while True:
            dest = work/f"print-{idx:03d}-{key}.png"
            try:
                with dest.open("xb") as out:
                    im.save(out,"PNG",dpi=(203.2,203.2))
                break
            except FileExistsError:
                idx += 1
        report[key] = dest.name
    sheets.append(report)
    page.clear()


def _place(page, w, h):
    """Place below any intersecting columns; leave caption and gutter space."""
    if not page:
        return 32,136
    positions = {32, *(x+im.width+32 for x,y,im,fig in page)}
    candidates = []
    for left in positions:
        if left + w > 1488:
            continue
        y = max((top+im.height+80 for x,top,im,fig in page
                 if left < x+im.width+32 and x < left+w+32),default=136)
        if y+h <= 2128:
            candidates.append((y,left))
    if candidates:
        y,x = min(candidates)
        return x,y


def review(items, work):
    """Return JSON-ready evidence and filenames relative to work; warnings only."""
    work = Path(work)
    work.mkdir(parents=True,exist_ok=True)
    warnings, figures, sheets, rows = [], [], [], []
    if Image is None:
        warnings.append("Pillow unavailable: SVG estimates only. Check print size and grayscale manually.")
    page = []
    for number,item in enumerate(items,1):
        name = str(item["id"])
        def warn(msg):
            warnings.append(f"{name}: {msg}")
        width = item.get("width_mm")
        assumed = not (isinstance(width,(float,int)) and math.isfinite(width) and width > 0)
        if assumed:
            width = 89
            warn("assuming 89 mm print width; confirm before publication")
        fig = dict(id=name,number=number,width_mm=width,assumed=assumed,texts=[],icons=[])
        figures.append(fig)
        im = None
        if Image is not None:
            try:
                im = _png(item["png"])
            except (OSError, ValueError, TypeError, KeyError, Image.DecompressionBombError) as exc:
                warn(f"PNG proof unavailable ({exc})")
        try:
            _profile(item,fig,im.convert("L") if im else None,warn)
            group = [(name,r) for r in fig["icons"]]
            _compare(group,warn)
            rows.extend(group)
        except (OSError, ValueError, ET.ParseError, TypeError, KeyError, OverflowError) as exc:
            warn(f"SVG estimates incomplete ({exc})")
        if im is None:
            continue
        # Fixed 8 pixels/mm. Keep only one sheet in memory; never fit-to-page.
        w,h = width * 8, width * 8 * im.height / im.width
        if min(w,h) < 1 or max(w,h) > 4096 or w*h > 10_000_000:
            warn("outside print sheet size budget; inspect at requested width manually")
            continue
        w,h = round(w),round(h)
        position = _place(page,w,h)
        if not position:
            _sheet(page,sheets,work)
        x,y = position or (32,136)
        page.append((x,y,im.resize((w,h),Image.Resampling.LANCZOS),fig))
    _sheet(page,sheets,work)
    if len(figures)>1:
        _compare(rows,lambda msg:warnings.append("series: " + msg))
    return dict(warnings=warnings,figures=figures,sheets=sheets,
                note="Advisory estimates at indicated widths; print at 100% and verify the 20 mm rule. "
                     "Check CSS, clipping, raster text, locked content and intentional differences manually.")
