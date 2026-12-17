"""Batch raster evidence. All geometry in the report uses declared canvas pixels."""
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

DEFAULTS = dict(ink=12, shrink=.60, drift=.30, delta_e=10, stroke_drift=.50)

try:
    from PIL import Image, ImageChops, ImageColor, ImageDraw
except ImportError:
    Image = None


def _lab(rgb):
    """sRGB, D65. Euclidean distance in these coordinates is Delta E 1976."""
    def linear(t):
        return t / 12.92 if t <= .04045 else ((t + .055) / 1.055) ** 2.4

    def f(t):
        return t**(1/3) if t > (6/29)**3 else t * (841/108) + 4/29

    r, g, b = (linear(v / 255) for v in rgb)
    x = f((.4124564*r + .3575761*g + .1804375*b) / .95047)
    y = f(.2126729*r + .7151522*g + .072175*b)
    z = f((.0193339*r + .119192*g + .9503041*b) / 1.08883)
    return (116*y - 16, 500*(x-y), 200*(y-z))


def _read(path):
    with open(path, "rb") as fp:
        header = fp.read(25)
        if header.startswith(b"\x89PNG") and header[24:] == b"\x10":
            raise ValueError("16-bit PNG requires a native-depth pixel comparison")
    with Image.open(path, formats=["PNG", "JPEG"]) as im:
        if getattr(im, "n_frames", 1) != 1:
            raise ValueError("expected a single still image")
        return im.convert("RGBA")


def _flat(im, bg):
    page = Image.new("RGB", im.size, bg)
    page.paste(im, mask=im.getchannel("A"))
    return page


def _rect(box, size, im):
    x, y, w, h = map(float, box)
    W, H = size
    if not (0 <= x < x+w <= W+.01 and 0 <= y < y+h <= H+.01):
        raise ValueError(f"bad or out-of-canvas box {box}")
    return (math.floor(x*im.width/W), math.floor(y*im.height/H),
            min(im.width, math.ceil((x+w)*im.width/W)), min(im.height, math.ceil((y+h)*im.height/H)))


def _mask(crop, bg, threshold):
    r, g, b = ImageChops.difference(crop, Image.new("RGB", crop.size, bg)).split()
    contrast = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return contrast, contrast.point(lambda v: 255 if v > threshold else 0)


def _stroke(contrast, threshold, sx, sy):
    # Lower quartile of high-contrast horizontal/vertical run lengths.
    cutoff = max(threshold, contrast.getextrema()[1] * .65)
    mask = contrast.point(lambda v: 255 if v > cutoff else 0)
    lengths = Counter()
    for m, scale in [(mask, sx), (mask.transpose(4), sy)]:  # TRANSPOSE
        raw = m.tobytes()
        for i in range(0, len(raw), m.width):
            lengths.update((a.end()-a.start()) / scale
                           for a in re.finditer(b"\xff+", raw[i:i+m.width]))
    skip = sum(lengths.values()) // 4
    for length, count in sorted(lengths.items()):
        skip -= count
        if skip < 0:
            return round(length, 3)


def _limits(row, limits, errors):
    for key, target in limits.items():
        side, _, name = key.partition("_")
        if side not in ("min", "max") or name not in (
                "width_px", "height_px", "height_mm", "width_mm", "area_px"):
            errors.append(f"{row['roi']} unsupported limit {key}")
        elif row.get(name) is None or not math.isfinite(float(target)):
            errors.append(f"{row['roi']} cannot check {key}")
        elif (row[name] < float(target) if side == "min" else row[name] > float(target)):
            errors.append(f"{row['roi']} {name}={row[name]} violates {key}={target}")


def _measure(im, src, size, mm, item, row, bg, style, t, report):
    name = row["roi"]
    review, errors = report["review"], report["errors"]
    bg = ImageColor.getrgb(item.get("background", bg))
    W, H = size
    sx, sy = im.width/W, im.height/H
    rect = _rect(item["box"], size, im)
    crop = _flat(im.crop(rect), bg)
    contrast, mask = _mask(crop, bg, t["ink"])
    bbox = mask.getbbox()
    if not bbox:
        row.update(width_px=0, height_px=0, area_px=0)
        (review if contrast.getbbox() else errors).append(f"{name} blank or below ink threshold")
        _limits(row, item.get("limits", {}), errors)
        return
    l, u, r, b = bbox
    w, h = (r-l)/sx, (b-u)/sy
    n = mask.histogram()[255]
    row.update(box=[(rect[0]+l)/sx, (rect[1]+u)/sy, w, h], width_px=w, height_px=h,
               area_px=n/(sx*sy), height_fraction=h/H, width_fraction=w/W,
               occupancy=n/(mask.width*mask.height), stroke_px=_stroke(contrast, t["ink"], sx, sy))
    if mm:
        row.update(height_mm=h*mm/W, width_mm=w*mm/W, stroke_mm=row["stroke_px"]*mm/W)
    em = (style.get("sizes") or {}).get(item.get("role")) if row["kind"] == "label" else None
    if isinstance(em, (int, float)) and em > 0:
        row["height_em"] = h/em
        if not .4 <= h/em <= 1.4:
            review.append(f"{name} ink height {h/em:.2f} em, inspect glyphs and line breaks")
    _limits(row, item.get("limits", {}), errors)
    if l == 0 or u == 0 or r == mask.width or b == mask.height:
        edge = (rect[0]+l == 0 or rect[1]+u == 0 or rect[0]+r == im.width or rect[1]+b == im.height)
        review.append(f"{name} ink touches {'canvas' if edge else 'ROI'} edge, inspect clipping")
    if src:
        old = _flat(src.crop(_rect(item["box"], size, src)), bg)
        _, before = _mask(old, bg, t["ink"])
        if before.getbbox():
            x0, y0, x1, y1 = before.getbbox()
            ratios = [w*src.width/W/(x1-x0), h*src.height/H/(y1-y0)]
            row["size_vs_source"] = ratios
            if min(ratios) < t["shrink"]:
                review.append(f"{name} visible size shrank vs original {ratios}")
    # Exclude page pixels before counting. Avoid quantizing gradients into false matches.
    crop.paste(bg, (0, 0, crop.width, crop.height), ImageChops.invert(mask))
    colors = crop.getcolors(65536)
    if not colors:
        review.append(f"{name} complex color distribution, palette not checked")
        return
    peaks = sorted(((count, c) for count, c in colors if c != bg), reverse=True)[:4]
    row["ink_colors"] = [{"rgb": "#%02x%02x%02x" % c, "share": count/n} for count, c in peaks]
    targets = [item["color"]] if item.get("color") else style.get("palette")
    if targets:
        lab = _lab(peaks[0][1])
        d, nearest = min((math.dist(lab, _lab(ImageColor.getrgb(c))), c) for c in targets)
        row.update(delta_e=round(d, 3), nearest=nearest)
        if d > t["delta_e"]:
            review.append(f"{name} modal ink differs from {nearest}, delta E {d:.1f}")


def _compare(groups, t, report):
    for key, rows in groups.items():
        units = "mm" if all("height_mm" in r for r in rows) else "px"
        metrics = ["height_" + units, "stroke_" + units, "height_fraction"]
        if rows[0]["kind"] == "object":
            metrics.extend(["width_" + units, "occupancy", "width_fraction", "area_px"])
        stats = report["groups"][key] = {"members": [r["roi"] for r in rows]}
        colors = [(r["roi"], _lab(ImageColor.getrgb(r["ink_colors"][0]["rgb"])))
                  for r in rows if r.get("ink_colors")]
        if len(colors) > 1:
            first, lab = colors[0]
            d, other = max((math.dist(lab, c), roi) for roi, c in colors[1:])
            stats["max_delta_e_vs_first"] = round(d, 3)
            if d > t["delta_e"]:
                report["review"].append(f"{key} ink drift {first} vs {other}, delta E {d:.1f}")
        for m in metrics:
            valid = [r for r in rows if r.get(m)]
            if not valid:
                continue
            a, b = min(valid, key=lambda r: r[m]), max(valid, key=lambda r: r[m])
            values = [r[m] for r in valid]
            mean = sum(values)/len(values)
            stats[m] = {"min": a[m], "median": median(values), "max": b[m],
                        "variance": sum((v-mean)**2 for v in values)/len(values)}
            if m.endswith("_fraction") or m == "area_px":
                continue  # Panel aspect and resolution may intentionally differ.
            limit = t["stroke_drift" if m.startswith("stroke_") else "drift"]
            if b[m]/a[m] - 1 > limit:
                report["review"].append(f"{key} {m} drift {a['roi']}={a[m]:.3g} vs {b['roi']}={b[m]:.3g}")


def _contact(thumbs, audit, report):
    for k in range(0, len(thumbs), 8):
        page = thumbs[k:k+8]
        sheet = Image.new("RGB", (1024, 340*((len(page)+1)//2)), "#e6ebef")
        draw = ImageDraw.Draw(sheet)
        for j, (title, im) in enumerate(page):
            x, y = 512*(j%2), 340*(j//2)
            sheet.paste(im, (x+(512-im.width)//2, y+24+(310-im.height)//2))
            draw.text((x+10, y+5), title, fill="#172f42")
        filename = "contact.png" if not k else f"contact-{k//8+1}.png"
        sheet.save(audit / filename)
        report["sheets"].append(filename)


def _required(fig):
    return fig.get("protect") or fig.get("clean") or any(i.get("limits") for k in ("objects", "labels")
                                     for i in fig.get(k, []))


def measure(rows, style, audit, refs=()):
    """Read finished PNG/JPEG files, without modifying input or delivery files."""
    rows, refs = list(rows), list(refs)
    errors, review, thumbs, groups = [], [], [], defaultdict(list)
    report = dict(errors=errors, review=review, panels=[], protected=[], table=[], groups={},
                  status="skipped", sheets=[], ocr="skipped", vlm="skipped",
                  reason="Pixel measurements only. For OCR and visual inspection see observations.")
    if not rows and not refs:
        return report
    if Image is None:
        report["status"] = "unavailable"
        review.append("Pillow unavailable, no pixel checks")
        if any(_required(f) for f, _ in rows):
            errors.append("required pixel checks unavailable")
        return report
    audit = Path(audit)
    audit.mkdir(parents=True, exist_ok=True)
    t = DEFAULTS.copy()
    for k in t:
        v = (style.get("thresholds") or {}).get(k, t[k])
        if type(v) in (int, float) and math.isfinite(v) and 0 <= v <= (254 if k == "ink" else math.inf):
            t[k] = v
        else:
            errors.append(f"invalid threshold {k}")
    report["thresholds"] = t
    bg = style.get("background") or "#ffffff"
    failures = (OSError, ValueError, TypeError, Image.DecompressionBombError)
    for idx, (fig, path) in enumerate(rows + [(None, p) for p in refs], 1):
        fid = str(fig["id"]) if fig else Path(path).name
        panel = {"id": fid, "index": idx, "kind": "output" if fig else "reference"}
        report["panels"].append(panel)
        try:
            if not path:
                raise ValueError("no raster")
            im = _read(path)
            page = _flat(im, bg)
            if fig and all(a == b for a,b in page.getextrema()):
                errors.append(f"{fid} blank single-color raster")
            panel["raster"] = list(im.size)
            if fig and style.get("grayscale") is True:
                filename = "grayscale.png" if idx == 1 else f"grayscale-{idx}.png"
                dpi = im.width * 25.4 / fig["width_mm"] if fig.get("width_mm") else None
                page.convert("L").save(audit / filename, **({"dpi": (dpi, dpi)} if dpi else {}))
                panel["grayscale"] = filename
            scale = min(498/page.width, 310/page.height)
            thumb = page.resize(tuple(max(1, round(v*scale)) for v in page.size))
            title = fid if fid.isascii() and fid.isprintable() else ""
            thumbs.append((f"{idx}  {panel['kind']}   {title[:58]}   {im.width} x {im.height}", thumb))
        except failures as exc:
            review.append(f"{fid} raster unavailable: {exc}")
            if fig and _required(fig):
                errors.append(f"{fid} required pixel checks unavailable")
            continue
        if not fig:
            continue
        report["status"] = "checked"
        size = fig["size"]
        if abs(im.height - im.width*size[1]/size[0]) > 1:
            review.append(f"{fid} raster and declared aspect ratios differ")
        src = None
        if fig.get("_original"):
            try:
                src = _read(fig["_original"])
            except failures as exc:
                review.append(f"{fid} original unavailable: {exc}")
        for j, zone in enumerate(fig.get("clean", [])):
            try:
                target = ImageColor.getcolor(zone.get("color", bg), "RGBA")
                tile = im.crop(_rect(zone["box"], size, im))
                tolerance = zone.get("tolerance", 0)
                if type(tolerance) is not int or not 0 <= tolerance <= 255:
                    raise ValueError("invalid channel tolerance")
                diff = ImageChops.difference(tile, Image.new("RGBA",tile.size,target))
                peak = max(pair[1] for pair in diff.getextrema())
                panel.setdefault("background", []).append({"box":zone["box"], "max_error":peak})
                if peak > tolerance:
                    errors.append(f"{fid} clean[{j}] background error {peak} > {tolerance}")
            except failures as exc:
                errors.append(f"{fid} clean[{j}] unchecked: {exc}")
        for j, box in enumerate(fig.get("protect", [])):
            try:
                rect = _rect(box, size, im)
                if not src or src.size != im.size:
                    raise ValueError("same-resolution original required")
                ok = im.crop(rect).tobytes() == src.crop(rect).tobytes()
                report["protected"].append(dict(id=fid, box=box, equal=ok))
                if not ok:
                    errors.append(f"{fid} protected[{j}] RGBA changed")
            except failures as exc:
                errors.append(f"{fid} protected[{j}] unchecked: {exc}")
        for kind in ("object", "label"):
            for item in fig.get(kind+"s", []):
                roi = f"{fid}/{item['id']}"
                if not item.get("box"):
                    (errors if item.get("limits") else review).append(f"{roi} no ROI box")
                    continue
                row = dict(roi=roi, kind=kind)
                report["table"].append(row)
                try:
                    _measure(im, src, size, fig.get("width_mm"), item, row, bg, style, t, report)
                except failures as exc:
                    errors.append(f"{roi} incomplete measurement: {exc}")
                identity = item.get("class" if kind == "object" else "role")
                if identity and row.get("area_px"):
                    key = json.dumps([kind, identity, item.get("state")], ensure_ascii=False, sort_keys=True)
                    groups[key].append(row)
    _compare(groups, t, report)
    _contact(thumbs, audit, report)
    if rows and report["status"] == "skipped":
        report["status"] = "unavailable"
    return report
