"""Post-draw measurements, separate numerical reference and physical file checks."""
import itertools
import math
import re
import statistics
from xml.etree import ElementTree
import numpy as np
from PIL import Image
import matplotlib.colors as colors
from matplotlib.text import Text
from matplotlib import font_manager, ft2font


def reference(values, error):
    vals = list(map(float, values))
    n = len(vals)
    mean = math.fsum(vals)/n
    if error == "none" or n < 2:
        return mean, None
    s = statistics.stdev(vals)
    if error in ("sem", "ci95"):
        s /= math.sqrt(n)
    if error == "ci95":
        from scipy.stats import t
        s *= t.isf(.025, n-1)
    return mean, [mean-s, mean+s]


class Audit:
    """Expected values are frozen at registration; observed values come from artists after draw."""
    def __init__(self):
        self.probes = []
        self.mapping = []

    def add(self, label, expected, getter, records=(), field=None):
        if isinstance(expected, np.ndarray):
            expected = expected.copy()
        ids = list(map(int, records))
        if ids:
            self.mapping.append({"element": label, "field": field, "snapshot_records_in_order": ids})
        self.probes.append((label, expected, getter))

    def check(self):
        results = []
        for label, expected, getter in self.probes:
            try:
                actual = getter()
                if isinstance(expected, (str, tuple, bool)):
                    ok = expected == actual
                    delta = None
                else:
                    a = np.asarray(actual, float)
                    b = np.asarray(expected, float)
                    ok = a.shape == b.shape and np.allclose(a, b, rtol=1e-8, atol=1e-10, equal_nan=True)
                    diff = abs(a-b) if a.shape == b.shape else None
                    delta = float(np.max(diff[np.isfinite(diff)])) if diff is not None and np.isfinite(diff).any() else None
                def brief(z):
                    if isinstance(z, (list, np.ndarray)):
                        v = np.asarray(z)
                        return v.tolist() if v.size <= 12 else {"shape": list(v.shape), "first": v.ravel()[:6].tolist()}
                    return z
                results.append(dict(check=label, status="PASS" if ok else "FAIL", expected=brief(expected),
                                    observed=brief(actual), max_abs_delta=delta))
            except Exception as e:
                results.append(dict(check=label, status="FAIL", reason=str(e)))
        return results


def palette_check(palette):
    # Screen simulation only. Distances in linear RGB are not perceptual guarantees.
    rgb = np.array([colors.to_rgb(c) for c in palette])
    lin = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
    gray = lin @ np.array([.2126, .7152, .0722])
    deutan = np.clip(lin @ np.array([[.367, .861, -.228], [.280, .673, .047], [-.012, .043, .969]]).T, 0, 1)
    risks = []
    for i, j in itertools.combinations(range(len(rgb)), 2):
        g, d = abs(gray[i]-gray[j]), np.linalg.norm(deutan[i]-deutan[j])
        if g < .10 or d < .15:
            risks.append(dict(series=[i+1, j+1], luminance_gap=g, deutan_distance=d))
    return risks


def visible_ticks(axis):
    """The locator often returns one candidate beyond each end of the viewport."""
    lo, hi = sorted(axis.get_view_interval())
    eps = (hi-lo)*1e-10
    return [t for t in axis.get_major_ticks() if lo-eps <= t.get_loc() <= hi+eps]


def axis_record(ax, key):
    axis = getattr(ax, key+"axis")
    ticks = visible_ticks(axis)
    return {"label":axis.get_label_text(), "limits":list(axis.get_view_interval()),
            "tick_values":[t.get_loc() for t in ticks],
            "tick_text":[t.label1.get_text() if t.label1.get_visible() else "" for t in ticks],
            "offset":axis.get_offset_text().get_text(), "scale":axis.get_scale()}


def layout(fig, axes, size):
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    hidden = set()
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for tick in set(axis.get_major_ticks()) - set(visible_ticks(axis)):
                hidden.update((tick.label1, tick.label2))
            lo,hi=sorted(axis.get_view_interval())
            for tick in axis.get_minor_ticks():
                if not lo<=tick.get_loc()<=hi:
                    hidden.update((tick.label1,tick.label2))
    texts = [x for x in fig.findobj(Text) if x not in hidden and x.get_visible() and x.get_text().strip()]
    def box(x):
        return x.get_window_extent(rend)
    frame = fig.bbox.padded(1.0)
    issues = set()
    sizes = []
    coverage = {}
    for x in texts:
        bb = box(x)
        if not bb.width or not bb.height:
            continue
        sizes.append(x.get_fontsize())
        if not (frame.contains(bb.xmin, bb.ymin) and frame.contains(bb.xmax, bb.ymax)):
            issues.add("outside canvas: " + x.get_text())
        path = font_manager.findfont(x.get_fontproperties())
        if path not in coverage:
            coverage[path] = ft2font.FT2Font(path).get_charmap()
        absent = {ch for ch in x.get_text() if not ch.isspace() and ord(ch) not in coverage[path]}
        if absent:
            issues.add("missing glyphs: " + "".join(sorted(absent)))
    for ax in axes:
        for labels in (ax.get_xticklabels(), ax.get_yticklabels()):
            b = [box(t) for t in labels if t not in hidden and t.get_visible() and t.get_text()]
            if any(x.overlaps(y) for x, y in itertools.combinations(b, 2)):
                issues.add("tick overlap")
        leg = ax.get_legend()
        if leg is not None and box(leg).overlaps(ax.bbox):
            issues.add("legend intersects data region")
    if sizes and min(sizes) < size - .01:
        issues.add("font smaller than minimum")
    return {"min_pt": min(sizes) if sizes else None, "issues": sorted(issues),
            "fonts": [p.replace("\\", "/").split("/")[-1] for p in coverage]}


def verify_file(path, mm, dpi):
    fmt = path.suffix[1:]
    info = {"file": path.name, "bytes": path.stat().st_size}
    issues = []
    if fmt in ("png", "tiff"):
        with Image.open(path) as im:
            im.load()
            info.update(pixels=list(im.size), dpi=list(im.info.get("dpi", [])))
            if not info["dpi"] or any(abs(dpi-d) > 1 for d in info["dpi"]):
                issues.append("DPI metadata")
            if any(abs(px-v*dpi/25.4) > 1.1 for px, v in zip(im.size, mm)):
                issues.append("pixel dimensions")
            if im.convert("L").getextrema()[0] == im.convert("L").getextrema()[1]:
                issues.append("blank raster")
    elif fmt == "svg":
        root = ElementTree.parse(path).getroot()
        pt = [float(root.attrib[k].removesuffix("pt")) for k in ("width", "height")]
        info.update(points=pt, text_mode="editable" if root.find(".//{*}text") is not None else "paths")
        if any(abs(p-v*72/25.4) > .1 for p, v in zip(pt, mm)):
            issues.append("SVG dimensions")
    elif fmt == "pdf":
        raw = path.read_bytes()
        box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)", raw)
        info["embedded_font_streams"] = len(re.findall(rb"/FontFile[23]?\b", raw))
        info["type3"] = bool(re.search(rb"/Subtype\s*/Type3\b", raw))
        if not info["embedded_font_streams"] or info["type3"]:
            issues.append("font embedding or Type3")
        if not box or any(abs(float(p)-v*72/25.4) > .1 for p, v in zip(box.groups(), mm)):
            issues.append("PDF MediaBox")
        if not raw.startswith(b"%PDF") or not raw.rstrip().endswith(b"%%EOF"):
            issues.append("PDF integrity")
    else:
        raise ValueError("Unknown format " + fmt)
    return dict(info, issues=issues, status="FAIL" if issues else "PASS")
