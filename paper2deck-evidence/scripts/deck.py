"""Render an evidence-bound plan. No inference, downloads or edits to originals."""
from __future__ import annotations

import io
import math
import os
import re
import tempfile
import unicodedata
import uuid
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import PP_PLACEHOLDER as PH, MSO_SHAPE_TYPE, MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import _Relationship
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt


def _load(path):
    """Handle .potx without altering the template on disk."""
    with ZipFile(path) as z:
        if any(n.lower().endswith("vbaproject.bin") for n in z.namelist()):
            raise ValueError("Use a macro-free PPTX/POTX copy")
        if b"presentationml.template.main+xml" not in z.read("[Content_Types].xml"):
            return Presentation(path)
        data = io.BytesIO()
        with ZipFile(data, "w") as target:
            for n in z.namelist():
                b = z.read(n)
                if n == "[Content_Types].xml":
                    b = b.replace(b"presentationml.template.main+xml",
                                  b"presentationml.presentation.main+xml")
                target.writestr(n, b)
    data.seek(0)
    return Presentation(data)


def _masters(prs, template):
    """Transfer only master/layout graphs, keeping their internal rIds intact."""
    if (prs.slide_width, prs.slide_height) != (template.slide_width, template.slide_height):
        raise ValueError("Master transfer needs matching page sizes. Recompose on template instead.")
    package = prs.part.package
    used = {str(p.partname) for p in package.iter_parts()}
    copied = {}

    def copy(part):
        if part in copied:
            return copied[part]
        if str(part.partname).startswith("/ppt/slides/"):
            raise ValueError("Master links to sample slide. Remove internal jump in a copy first.")
        name = PurePosixPath(str(part.partname))
        path = str(name)
        while path in used:
            path = str(name.parent / ("p2d_" + PurePosixPath(path).name))
        used.add(path)
        new = type(part).load(PackURI(path), part.content_type, package, part.blob)
        copied[part] = new
        for r in part.rels.values():
            dest = r.target_ref if r.is_external else copy(r.target_part)
            new.rels._rels[r.rId] = _Relationship(
                new.partname.baseURI, r.rId, r.reltype, r._target_mode, dest)
        return new

    entries = prs._element.find(qn("p:sldMasterIdLst"))
    ids = [int(e.get("id")) for m in prs.slide_masters for e in
           m._element.xpath("./p:sldLayoutIdLst/p:sldLayoutId")]
    count = max([2147483647] + [int(e.get("id")) for e in entries] + ids)
    imported = []
    for m in template.slide_masters:
        part = copy(m.part)
        rid = prs.part.relate_to(part, RT.SLIDE_MASTER)
        e = OxmlElement("p:sldMasterId")
        count += 1
        e.set("id", str(count))
        e.set(qn("r:id"), rid)
        entries.append(e)
        for child in part._element.xpath("./p:sldLayoutIdLst/p:sldLayoutId"):
            count += 1
            child.set("id", str(count))
        imported.append(part.slide_master)
    return imported


def _label(shape):
    return shape.placeholder_format.type if shape.is_placeholder else None


TITLES = {PH.TITLE, PH.CENTER_TITLE, PH.VERTICAL_TITLE}
BODY = {PH.BODY, PH.OBJECT, PH.SUBTITLE, PH.VERTICAL_BODY, PH.VERTICAL_OBJECT}
MEDIA = {PH.PICTURE, PH.TABLE, PH.CHART, PH.BITMAP}
VISUALS = ("image", "chart", "table", "flow")
SPECIAL = {"image": {PH.PICTURE, PH.BITMAP}, "table": {PH.TABLE}, "chart": {PH.CHART},
           "flow": set(), None: set()}
CHART_TYPES = dict(bar=XL_CHART_TYPE.BAR_CLUSTERED, column=XL_CHART_TYPE.COLUMN_CLUSTERED,
                   line=XL_CHART_TYPE.LINE_MARKERS)


def _index(seq, index, label):
    if type(index) is not int or not 0 <= index < len(seq):
        raise ValueError(f"Invalid {label} {index!r}, expected 0..{len(seq)-1}")
    return seq[index]


def _rectangle(key, coords, size):
    if (not isinstance(coords, (tuple, list)) or len(coords) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in coords)):
        raise ValueError(f"{key} requires four finite fractions [left,top,width,height]")
    x, y, dx, dy = coords
    box = tuple(int(b*d) for b, d in zip(coords, size*2))
    if min(x, y) < 0 or min(box[2:]) <= 0 or max(x+dx, y+dy) > 1.000001:
        raise ValueError(f"{key} rectangle outside slide")
    return box


def _validate(spec, cfg):
    sid = spec["id"]
    kinds = [k for k in VISUALS if spec.get(k) is not None]
    if len(kinds) > 1:
        raise ValueError(f"{sid}: choose one primary visual")
    if spec.get("image2") is not None and not spec.get("image"):
        raise ValueError(f"{sid}: image2 requires image")
    for key in ("image", "image2"):
        im = spec.get(key)
        if im is not None and (not isinstance(im, dict) or not im.get("path") or
                not str(im.get("caption") or "").strip() or im.get("evidence") not in spec["evidence"]):
            raise ValueError(f"{sid}: {key} requires path, caption and a slide evidence id")
    if "flow" in kinds:
        flow = spec["flow"]
        if (not isinstance(flow, list) or not 2 <= len(flow) <= 6 or
                any(not isinstance(step, str) or not step.strip() for step in flow)):
            raise ValueError(f"{sid}: flow requires 2–6 nonempty labels")
    if "table" in kinds:
        rows = spec["table"]
        if not isinstance(rows, list) or not rows or any(
                not isinstance(r, list) or not r or len(r) != len(rows[0]) for r in rows):
            raise ValueError(f"{sid}: table must be a nonempty rectangular matrix including header")
    if "chart" in kinds:
        d = spec["chart"]
        if (not isinstance(d, dict) or d.get("type") not in CHART_TYPES
                or not isinstance(d.get("categories"), list) or not d["categories"]
                or not isinstance(d.get("series"), list) or not d["series"]):
            raise ValueError(f"{sid}: chart requires bar/line/column, categories and series")
        for name in d["categories"] + [s.get("name") if isinstance(s, dict) else None for s in d["series"]]:
            if (type(name) not in (str, int, float) or not str(name).strip()
                    or isinstance(name, float) and not math.isfinite(name)
                    or str(name).lower().startswith(("=", "{=", "http://", "https://", "mailto:", "external:", "internal:"))):
                raise ValueError(f"{sid}: need nonempty, literal category and series labels")
        for series in d["series"]:
            if not isinstance(series["name"], str):
                raise ValueError(f"{sid}: each chart series requires a text name")
            vals = series.get("values")
            if (not isinstance(vals, list) or len(vals) != len(d["categories"]) or
                    any(v is not None and (type(v) not in (int, float) or
                                           not math.isfinite(v)) for v in vals)):
                raise ValueError(f"{sid}: supply one finite number or null per chart category")
    for key in ("min_pt", "title_pt", "body_pt", "source_pt", "caption_pt",
                "table_pt", "flow_pt", "chart_pt", "gap_pt"):
        if key in cfg and (type(cfg[key]) not in (float, int) or
                           not (0 if key == "gap_pt" else 1) <= cfg[key] <= 400):
            raise ValueError(f"{sid}: invalid {key} {cfg[key]!r}")
    return kinds[0] if kinds else None


def _pick(master, spec):
    layouts = master.slide_layouts
    if "layout" in spec:
        return _index(layouts, spec["layout"], "layout")
    cover = spec.get("role") in ("cover", "title", "封面")
    visual = next((k for k in VISUALS if spec.get(k)), None)

    def score(layout):
        labels = [_label(p) for p in layout.placeholders]
        slots = sum(t in BODY for t in labels)
        media = sum(t in SPECIAL[visual] for t in labels)
        wrong = sum(t in MEDIA - SPECIAL[visual] for t in labels)
        return (5 * any(t in TITLES for t in labels)
                + (5 if cover else -5) * (PH.CENTER_TITLE in labels or PH.SUBTITLE in labels)
                - 3 * abs(slots + media - (int(bool(spec.get("points"))) + int(bool(visual))))
                - 4 * wrong - 6 * (not slots and bool(spec.get("points"))))
    if not len(layouts):
        raise ValueError("Selected master has no layouts")
    return max(layouts, key=score)


def _geometry(shape):
    return (shape.left, shape.top, shape.width, shape.height)


def _place(shape, box):
    shape.left, shape.top, shape.width, shape.height = map(int, box)


def _estimate(s):
    """Approximate width in em including Latin capitals and CJK fullwidth."""
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else
               .32 if c in " ilI1.,'|!" else .84 if c in "MW@%" else
               .67 if c.isupper() else .54 for c in str(s))


def _lines(text, ems):
    n = 1
    width = 0
    for item in re.findall(r"[a-zA-Z0-9._%+-]+|.", text, re.S):
        sz = _estimate(item)
        if item == "\n" or (width and width + sz > ems):
            width = 0
            n += 1
        if item != "\n":
            width += sz
    return n


def _face(font, name):
    if name:
        font.name = name
        # PowerPoint uses a distinct typeface for CJK glyphs.
        ea = font._rPr.find(qn("a:ea"))
        if ea is None:
            ea = OxmlElement("a:ea")
            font._rPr.insert_element_before(ea, "a:cs", "a:sym", "a:hlinkClick", "a:extLst")
        ea.set("typeface", name)


def _on_accent(cfg):
    """Prefer whichever of white and dark ink contrasts with an explicit fill."""
    accent = cfg.get("accent")
    if not accent:
        return RGBColor.from_string("FFFFFF")
    def luminance(color):
        channels = [x / 255 for x in RGBColor.from_string(color)]
        return sum(weight * (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4)
                   for weight, x in zip((.2126, .7152, .0722), channels))
    fill = luminance(accent)
    ink = "142E45"
    if (fill + .05) / (luminance(ink) + .05) > 1.05 / (fill + .05):
        return RGBColor.from_string(ink)
    return RGBColor.from_string("FFFFFF")


def _inherited_pt(slide, shape, title):
    if not shape.is_placeholder:
        return None
    layout = slide.slide_layout
    style = "titleStyle" if title else "bodyStyle"
    try:
        ph = next(p for p in layout.placeholders
                  if p.placeholder_format.idx == shape.placeholder_format.idx)
        sizes = ph.element.xpath("./p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr/@sz")
        if not sizes:
            sizes = layout.slide_master._element.xpath(
                f"./p:txStyles/p:{style}/a:lvl1pPr/a:defRPr/@sz")
        return int(sizes[0]) / 100 if sizes else None
    except StopIteration:
        return None


def _write(slide, shape, box, role, lines, cfg, report, warn, cover=False):
    title, body = role == "title", role == "body"
    key = "caption" if role == "caption2" else role
    if min(box[2:]) <= 0:
        raise ValueError(f"No space for {role}. Assign a larger slot.")
    auto = shape is None
    if auto:
        shape = slide.shapes.add_textbox(*map(int, box))
        shape.name = "P2D." + role
    elif box != _geometry(shape):
        _place(shape, box)
    tf = shape.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    if auto:
        tf.margin_top = tf.margin_bottom = tf.margin_left = tf.margin_right = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE if title else MSO_ANCHOR.TOP
    width = (box[2] - tf.margin_left - tf.margin_right) / 12700
    height = (box[3] - tf.margin_top - tf.margin_bottom) / 12700
    inherited = _inherited_pt(slide, shape, title)
    default = (42 if cover else 32) if title else 23 if body else 11 if role == "source" else 13
    size = start = float(cfg.get(key + "_pt", inherited or default))
    floor = float(cfg.get("min_pt", 16)) if title or body else size
    if size < floor:
        warn(f"{role} {size} pt below specified minimum {floor} pt")
    gap = float(cfg.get("gap_pt", 15 if auto else 12)) if body else 0

    def fits():
        ems = width / size * .96 - (1.2 if body and not auto else 0)
        n = sum(_lines(x, ems) for x in lines)
        return ems >= 1 and n * size * 1.28 + (len(lines)-1) * gap <= height and all(
            _estimate(x) <= ems for s in lines for x in re.findall("[a-zA-Z0-9._%+-]+", s))
    while not fits() and size > floor and not cfg.get("fixed_size"):
        size = max(size - 1, floor)
    if not fits():
        warn(f"{role} may overflow at {size:g} pt. Shorten, split or reassign slot.")
    report["text"].append(dict(role=role, name=shape.name, initial_pt=start, final_pt=size,
                               fits=fits(), box_emu=list(box)))
    for i, line in enumerate(lines):
        p = tf.add_paragraph() if i else tf.paragraphs[0]
        p.text = line
        if inherited is None or size != inherited or key + "_pt" in cfg:
            p.font.size = Pt(size)
        if auto or (body and "gap_pt" in cfg):
            p.space_before = Pt(0)
            p.space_after = Pt(gap if i < len(lines)-1 else 0)
        _face(p.font, cfg.get("font"))
        if auto:
            p.font.bold = title
            if cfg.get("_template") and ("ink" if title or body else "muted") not in cfg:
                p.font.color.theme_color = MSO_THEME_COLOR.TEXT_1
            else:
                p.font.color.rgb = RGBColor.from_string(
                    cfg.get("ink" if title or body else "muted", "142E45" if title or body else "365F67"))
    return shape


def _table(slide, box, rows, cfg, warn):
    n, m = len(rows), len(rows[0])
    obj = slide.shapes.add_table(n, m, *map(int, box))
    obj.name = "P2D.table"
    tab = obj.table
    pt = float(cfg.get("table_pt", max(cfg.get("min_pt", 16), 16)))
    widths = [max(4, max(_estimate(r[j]) for r in rows)) ** .75 for j in range(m)]
    for j, col in enumerate(tab.columns):
        col.width = int(box[2] * widths[j] / sum(widths))
    if pt < cfg.get("min_pt", 16):
        warn(f"table {pt:g} pt below specified minimum")
    heights = []
    oversize = []
    for i, row in enumerate(rows):
        lines = 1
        for j, v in enumerate(row):
            cell = tab.cell(i, j)
            cell.text = str(v)
            cell.margin_top = cell.margin_bottom = Pt(4)
            cell.margin_left = cell.margin_right = Pt(6)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            width = (tab.columns[j].width / 12700 - 12) / pt
            if width < 1 or any(_estimate(s) > width for s in re.findall(r"[a-zA-Z0-9._%+-]+", str(v))):
                oversize.append((i, j))
            lines = max(lines, _lines(str(v), width))
            cell.fill.solid()
            theme = cfg.get("_template") and not cfg.get("accent")
            if theme:
                cell.fill.fore_color.theme_color = (MSO_THEME_COLOR.ACCENT_1 if i == 0
                                                    else MSO_THEME_COLOR.BACKGROUND_1)
            else:
                cell.fill.fore_color.rgb = RGBColor.from_string(
                    cfg.get("accent", "175660") if i == 0 else ("F0F5F6" if i%2 else "FFFFFF"))
            for p in cell.text_frame.paragraphs:
                p.font.size, p.font.bold = Pt(pt), i == 0
                _face(p.font, cfg.get("font"))
                if theme and i:
                    p.font.color.theme_color = MSO_THEME_COLOR.TEXT_1
                else:
                    p.font.color.rgb = _on_accent(cfg) if i == 0 else RGBColor.from_string("142E45")
                p.alignment = PP_ALIGN.LEFT if not j else PP_ALIGN.RIGHT
        heights.append((pt * 1.25 * lines + 8)*12700)
    if oversize:
        warn(f"Table cells may overflow at {oversize[:5]} (zero-based). Use a wider layout.")
    if sum(heights) > box[3]:
        warn("Table likely too dense. Split rows or move secondary columns to notes.")
    for i, row in enumerate(tab.rows):
        row.height = int(heights[i] * min(1.45, box[3]/sum(heights)))
    return sum(row.height for row in tab.rows)


def _chart(slide, box, data, cfg):
    d = CategoryChartData()
    d.categories = data["categories"]
    for series in data["series"]:
        if len(series["values"]) != len(data["categories"]):
            raise ValueError("Category and value counts differ")
        d.add_series(series["name"], series["values"], series.get("format", "General"))
    obj = slide.shapes.add_chart(CHART_TYPES[data["type"]], *map(int, box), d)
    obj.name = "P2D.chart"
    ch = obj.chart
    ch.has_legend = True
    ch.legend.position = XL_LEGEND_POSITION.BOTTOM
    ch.legend.include_in_layout = False
    if data["type"] != "line" and all(
            v is None or v >= 0 for s in data["series"] for v in s["values"]):
        ch.value_axis.minimum_scale = 0
    ch.font.size = Pt(float(cfg.get("chart_pt", 15)))
    _face(ch.font, cfg.get("font"))
    if data.get("unit"):
        ch.value_axis.has_title = True
        ch.value_axis.axis_title.text_frame.text = data["unit"]


def _flow(slide, box, steps, cfg, report, warn):
    """Straight arrows connect rectangle ports so edits can move the nodes."""
    x, y, w, h = box
    n = len(steps)
    floor = cfg.get("min_pt", 16)
    pt = start = cfg.get("flow_pt", max(floor, 18))
    gap = Pt(18)
    horizontal = ((w-(n-1)*gap)/n >= Pt(5*floor) or
                  (h-(n-1)*gap)/n < Pt(1.4*floor+8))
    width = (w-(n-1)*gap)//n if horizontal else min(w, Pt(360))
    height = min(h, Pt(108)) if horizontal else (h-(n-1)*gap)//n
    if width <= Pt(18) or height <= Pt(10):
        raise ValueError("Insufficient flow slot. Shorten the sequence or enlarge visual.")

    def fits():
        ems = (width / 12700 - 14) / pt
        return all(_lines(s, ems)*pt*1.28+8 <= height/12700 and
                   all(_estimate(token) <= ems for token in re.findall(r"[a-zA-Z0-9._%+-]+", s))
                   for s in steps)
    while pt > floor and not cfg.get("fixed_size") and not fits():
        pt = max(pt-1, floor)
    ok = fits()
    if not ok or pt < floor:
        warn(f"flow may overflow or fall below minimum at {pt:g} pt. Shorten labels or change slot.")
    previous = None
    for i, label in enumerate(steps):
        left = x + (i*(width+gap) if horizontal else (w-width)//2)
        top = y + ((h-height)//2 if horizontal else i*(height+gap))
        node = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
        node.name = f"P2D.flow.{i}"
        node.shadow.inherit = False
        node.fill.solid()
        node.line.fill.background()
        if cfg.get("_template") and not cfg.get("accent"):
            node.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
        else:
            node.fill.fore_color.rgb = RGBColor.from_string(cfg.get("accent", "175660"))
        tf = node.text_frame
        tf.word_wrap, tf.auto_size = True, MSO_AUTO_SIZE.NONE
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = tf.margin_right = Pt(6)
        tf.margin_top = tf.margin_bottom = Pt(4)
        p = tf.paragraphs[0]
        p.text, p.alignment = label, PP_ALIGN.CENTER
        p.font.size = Pt(pt)
        p.font.color.rgb = _on_accent(cfg)
        _face(p.font, cfg.get("font"))
        report["text"].append(dict(role=f"flow.{i}", name=node.name, initial_pt=start,
                                   final_pt=pt, fits=ok, box_emu=list(_geometry(node))))
        if previous is not None:
            arrow = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, 1, 1)
            arrow.name = f"P2D.connector.{i-1}"
            arrow.begin_connect(previous, 3 if horizontal else 2)
            arrow.end_connect(node, 1 if horizontal else 0)
            arrow.line.width = Pt(2)
            arrow.line.color.theme_color = MSO_THEME_COLOR.TEXT_1
            end = OxmlElement("a:tailEnd")
            end.set("type", "triangle")
            arrow.ln.append(end)
        previous = node
    return (h+height)//2 if horizontal else h


def _visual(slide, box, spec, root, cfg, report, warn):
    x, y, w, height = box
    report["visual_box_emu"] = list(box)
    pair = bool(spec.get("image2"))
    width = (w-Pt(18))//2 if pair else w
    if min(width, height) < Pt(10):
        raise ValueError("Insufficient visual slot. Select a larger layout.")
    captions = ([spec[k]["caption"] for k in ("image", "image2") if spec.get(k)]
                if spec.get("image") else [spec.get("caption")])
    pt = cfg.get("caption_pt", 13)
    rows = max((_lines(c, width / Pt(pt) * .96) for c in captions if c), default=0)
    reserve = Pt(rows * pt * 1.35 + 3) if rows else 0
    h = height - reserve - (Pt(6) if rows else 0)
    if h < Pt(10):
        raise ValueError("Insufficient visual slot after captions. Shorten captions or enlarge visual.")

    def caption(i, left, bottom):
        if captions[i]:
            rect = (left, min(y+height-reserve, bottom+Pt(6)), width, reserve)
            _write(slide, None, rect, "caption2" if i else "caption", [captions[i]], cfg, report, warn)

    if spec.get("image"):
        bottoms = []
        for i, key in enumerate(("image", "image2") if pair else ("image",)):
            image = spec[key]
            path = root / image["path"]
            with Image.open(path) as im:
                iw, ih = im.size
                im.verify()
            scale = min(width/iw, h/ih)
            px, py = int(iw*scale), int(ih*scale)
            left = x + i*(w-width)
            pic = slide.shapes.add_picture(str(path), left+(width-px)//2, y+(h-py)//2, px, py)
            pic.name = "P2D." + key
            attrs = pic._element.nvPicPr.cNvPr
            attrs.set("descr", image.get("alt") or image["caption"])
            attrs.set("title", str(image["evidence"]))
            bottoms.append(pic.top+pic.height)
            if scale > 914400/90:
                warn(f"{key} below 90 effective ppi. Inspect axis labels or re-export crop.")
        for i in range(len(bottoms)):
            caption(i, x + i*(w-width), max(bottoms))
    elif spec.get("table"):
        used = _table(slide, (x, y, w, h), spec["table"], cfg, warn)
        caption(0, x, y+used)
    elif spec.get("flow"):
        used = _flow(slide, (x, y, w, h), spec["flow"], cfg, report, warn)
        caption(0, x, y+used)
    else:
        _chart(slide, (x, y, w, h), spec["chart"], cfg)
        caption(0, x, y+h)


def _find(shapes, key):
    matches = [s for s in shapes if (s.is_placeholder and s.placeholder_format.idx == key)
               or s.name == key or f"#{s.shape_id}" == key]
    if len(matches) != 1:
        raise ValueError(f"Expected one shape {key!r}, found {len(matches)}")
    return matches[0]


def _flatten(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _flatten(shape.shapes)
        else:
            yield shape


def _replace_unique(tf, needle, replacement, key):
    """A visually continuous phrase can span runs. Keep both outside styles intact."""
    if (not isinstance(needle, str) or not needle or not isinstance(replacement, str)
            or re.search(r"[\r\n\v]", needle + replacement)
            or tf.text.find(needle) < 0 or tf.text.find(needle) != tf.text.rfind(needle)):
        raise ValueError(f"{key} requires a unique match without line breaks")
    p = next(p for p in tf.paragraphs if needle in p.text)
    start, end = p.text.index(needle), p.text.index(needle) + len(needle)
    pos = 0
    # Map regular runs to their true paragraph offsets. Breaks and fields are protected.
    changes = []
    runs = iter(p.runs)
    for node in p._p:
        if node.tag == qn("a:r"):
            run = next(runs)
            s = run.text
            if pos < end and pos + len(s) > start:
                changes.append((run, s[:max(0, start-pos)] +
                                (replacement if not changes else "") + s[end-pos:]))
            pos += len(s)
        elif node.tag in (qn("a:br"), qn("a:fld")):
            stop = pos + (1 if node.tag == qn("a:br") else len(node.findtext(qn("a:t")) or ""))
            if pos < end and stop > start:
                raise ValueError(f"{key}: cannot edit a dynamic field or break")
            pos = stop
    expected = tf.text.replace(needle, replacement, 1)
    for run, text in changes:
        run.text = text
    if tf.text != expected:
        raise ValueError(f"{key}: ambiguous run positions")


def _write_text(tf, edit, key):
    if isinstance(edit, str):
        edit = {"text": edit}
    if "find" in edit:
        if set(edit) != {"find", "replace"}:
            raise ValueError(f"{key}: find requires only replace")
        _replace_unique(tf, edit["find"], edit["replace"], key)
        return
    if set(edit) - {"text", "paragraph", "expect"} or not isinstance(edit.get("text"), str):
        raise ValueError(f"{key}: expected a string, find/replace or paragraph/text")
    value = edit["text"]
    if "paragraph" in edit:
        old = _index(tf.paragraphs, edit["paragraph"], "paragraph").text
        if re.search(r"[\r\n]", value):
            raise ValueError(f"{key}: paragraph edit may not add paragraphs")
        replacements = [(edit["paragraph"], value)]
    else:
        old = tf.text
        replacements = list(enumerate(value.split("\n")))
    if "expect" in edit and edit["expect"] != old:
        raise ValueError(f"{key}: original text differs from expect")
    for j, line in replacements:
        p = tf.paragraphs[j] if j < len(tf.paragraphs) else tf.add_paragraph()
        if p.text == line:
            continue
        if p._p.xpath("./a:fld"):
            raise ValueError(f"{key}: dynamic field protected, use a precise find/replace")
        if p.runs and not p._p.xpath("./a:br") and "\v" not in line:
            p.runs[0].text = line
            for run in p.runs[1:]:
                p._p.remove(run._r)
        else:
            p.text = line
    if "paragraph" not in edit:
        for p in tf.paragraphs[len(replacements):]:
            if p._p.xpath("./a:fld"):
                raise ValueError(f"{key}: refusing to remove a dynamic field")
            p._p.getparent().remove(p._p)


def _patch_cells(shape, value, key, report):
    edits = value.get("cells", [value])
    if (not shape.has_table or not isinstance(edits, list) or not edits
            or "cells" in value and set(value) != {"cells"}):
        raise ValueError(f"{key}: expected one or more cells of a native table")
    seen = set()
    for edit in edits:
        coords = edit.get("cell") if isinstance(edit, dict) else None
        if not isinstance(coords, list) or len(coords) != 2:
            raise ValueError(f"{key}: cell needs [row,column]")
        if set(edit) - {"cell", "text", "expect"}:
            raise ValueError(f"{key}: expected cell, text and optional expect")
        r, c = coords
        _index(shape.table.rows, r, "row")
        _index(shape.table.columns, c, "column")
        cell = shape.table.cell(r, c)
        if (r, c) in seen or cell.is_spanned:
            raise ValueError(f"{key}: duplicate or hidden merged cell {coords}")
        seen.add((r, c))
        before = cell.text
        _write_text(cell.text_frame, {k: v for k, v in edit.items() if k != "cell"}, key)
        report["edits"].append({"shape": key, "cell": coords, "before": before, "after": cell.text})


def _patch_picture(slide, shape, value, spec, root):
    if (set(value) - {"image", "caption", "alt", "evidence"} or not value.get("caption")
            or value.get("evidence") not in spec["evidence"]):
        raise ValueError("Replacement image requires caption and slide evidence")
    blips = shape.element.xpath("./p:blipFill/a:blip")
    if (len(blips) != 1 or not blips[0].get(qn("r:embed")) or blips[0].get(qn("r:link"))
            or blips[0].xpath(".//a:extLst//@r:embed | .//a:extLst//@r:link")):
        raise ValueError("Edit a simple embedded picture without external or alternate sources")
    x, y, w, h = _geometry(shape)
    path = root / value["image"]
    with Image.open(path) as im:
        iw, ih = im.size
        im.verify()
    scale = min(w/iw, h/ih)
    width, height = int(iw*scale), int(ih*scale)
    _, rid = slide.part.get_or_add_image_part(str(path))
    old_rid = blips[0].get(qn("r:embed"))
    blips[0].set(qn("r:embed"), rid)
    for rect in shape.element.xpath("./p:blipFill/a:srcRect"):
        rect.getparent().remove(rect)
    # Never drop an image relationship still used by a logo elsewhere on this slide.
    if rid != old_rid and old_rid not in slide._element.xpath(".//@r:embed | .//@r:link | .//@r:id"):
        slide.part.drop_rel(old_rid)
    _place(shape, (x + (w-width)//2, y + (h-height)//2, width, height))
    attrs = shape.element.xpath("./p:nvPicPr/p:cNvPr")[0]
    attrs.set("descr", value.get("alt") or value["caption"])
    attrs.set("title", str(value["evidence"]))


def _patch_chart(shape, value, key):
    """Change only numeric worksheet cells and their cache, preserving native data and styling."""
    if __package__:
        from .review import _workbook
    else:
        from review import _workbook
    from xlsxwriter.utility import xl_col_to_name
    if not shape.has_chart or set(value) != {"chart"}:
        raise ValueError(f"{key}: expected an existing native chart")
    data = value["chart"]
    _validate({"id": key, "chart": data}, {})
    chart = shape.chart
    if (len(chart.plots) != 1 or chart.chart_type != CHART_TYPES[data["type"]]
            or chart._element.xpath(".//c:errBars|.//c:trendline|.//c:logBase|.//c:dLbl/c:tx")):
        raise ValueError(f"{key}: need same simple chart type without dependent annotations")
    axis = chart.value_axis
    if ((axis.axis_title.text_frame.text if axis.has_title else "") != (data.get("unit") or "")
            or [c.label for c in chart.plots[0].categories] != list(map(str, data["categories"]))
            or [s.name for s in chart.series] != [s["name"] for s in data["series"]]):
        raise ValueError(f"{key}: series, categories, order and unit must match original")
    book = chart.part.chart_workbook.xlsx_part
    if book is None:
        raise ValueError(f"{key}: expected embedded workbook")
    # Multiple shapes sharing the same rId count as one relationship. Guard both cases.
    owners = [r.target_part for p in chart.part.package.iter_parts()
              for r in p.rels.values() if not r.is_external and r.target_part in (chart.part, book)]
    if (owners.count(chart.part) != 1 or owners.count(book) != 1
            or shape.part._element.xpath(".//c:chart/@r:id").count(
                shape.element.xpath(".//c:chart/@r:id")[0]) != 1):
        raise ValueError(f"{key}: shared chart or workbook, make an independent copy first")
    old = [{"name": s.name, "values": list(s.values)} for s in chart.series]
    # This checks that all chart formulas point to the specified sheet, rows and columns.
    before = _workbook(chart, {**data, "series": old})
    path = "xl/worksheets/sheet1.xml"
    out = io.BytesIO()
    with ZipFile(io.BytesIO(book.blob)) as src, ZipFile(out, "w") as dst:
        if any(n.lower().endswith("vbaproject.bin") for n in src.namelist()):
            raise ValueError(f"{key}: macro workbook unsupported")
        sheet = etree.fromstring(src.read(path), parser=etree.XMLParser(resolve_entities=False))
        cells = {c.get("r"): c for c in sheet.findall(".//{*}c")}
        for j, (series, request) in enumerate(zip(chart.series, data["series"]), 1):
            col = xl_col_to_name(j)
            ref = series._element.xpath("./c:val/c:numRef")
            n = len(data["categories"])
            if len(ref) != 1:
                raise ValueError(f"{key}: chart needs contiguous category rows and series columns")
            cache = ref[0].find(qn("c:numCache"))
            if (cache is None or cache.find(qn("c:ptCount")) is None
                    or cache.find(qn("c:ptCount")).get("val") != str(n)):
                raise ValueError(f"{key}: invalid chart cache")
            if "format" in request and cache.findtext(qn("c:formatCode")) != request["format"]:
                raise ValueError(f"{key}: numeric format change requires chart rebuild")
            for i, v in enumerate(request["values"]):
                if v is not None and ((axis.minimum_scale is not None and v < axis.minimum_scale)
                        or (axis.maximum_scale is not None and v > axis.maximum_scale)):
                    raise ValueError(f"{key}: value outside fixed axis range")
                if v == old[j-1]["values"][i]:
                    continue
                addr = f"{col}{i+2}"
                c = cells.get(addr)
                if c is None or c.get("t", "n") != "n":
                    raise ValueError(f"{key}: {addr} must be an existing numeric or blank cell")
                pt = cache.find(f"{{*}}pt[@idx='{i}']")
                node = c.find("{*}v")
                if v is None:
                    if node is not None:
                        c.remove(node)
                    if pt is not None:
                        cache.remove(pt)
                else:
                    if node is None:
                        node = etree.SubElement(c, etree.QName(etree.QName(c).namespace, "v"))
                    node.text = str(v)
                    if pt is None:
                        pt = OxmlElement("c:pt")
                        pt.set("idx", str(i))
                        pt.append(OxmlElement("c:v"))
                        at = next((k for k, el in enumerate(cache) if el.tag == qn("c:extLst") or
                                   el.tag == qn("c:pt") and int(el.get("idx")) > i), len(cache))
                        cache.insert(at, pt)
                    pt.find(qn("c:v")).text = str(v)
        for entry in src.infolist():
            blob = (etree.tostring(sheet, encoding="UTF-8", xml_declaration=True, standalone=True)
                    if entry.filename == path else src.read(entry))
            dst.writestr(entry, blob)
    book.blob = out.getvalue()
    if [list(s.values) for s in chart.series] != [s["values"] for s in data["series"]]:
        raise ValueError(f"{key}: chart cache after edit differs from plan")
    return {"shape": key, "before": old, "after": data["series"],
            "before_xlsx_sha256": before, "after_xlsx_sha256": _workbook(chart, data)}


def _patch(slide, spec, root, report):
    """Apply each selector once. A failed precondition aborts before any file is saved."""
    seen = set()
    for key, value in spec.get("edits", {}).items():
        shape = _find(_flatten(slide.shapes), key)
        if shape.shape_id in seen:
            raise ValueError(f"{key}: repeated target, choose its name or id only once")
        seen.add(shape.shape_id)
        if isinstance(value, dict) and ("cell" in value or "cells" in value):
            _patch_cells(shape, value, key, report)
        elif isinstance(value, dict) and "image" in value:
            _patch_picture(slide, shape, value, spec, root)
            report["edits"].append({"shape": key, "image": value["image"],
                                    "box_emu": list(_geometry(shape))})
        elif isinstance(value, dict) and "chart" in value:
            report["edits"].append(_patch_chart(shape, value, key))
        elif shape.has_text_frame and isinstance(value, (str, dict)):
            if isinstance(value, dict) and "find" not in value and "paragraph" not in value:
                raise ValueError(f"{key}: specify a paragraph, find/replace or a simple text string")
            before = shape.text
            _write_text(shape.text_frame, value, key)
            report["edits"].append({"shape": key, "before": before, "after": shape.text})
        else:
            raise ValueError(f"{key}: incompatible edit or target shape")


def _compose(slide, spec, root, size, cfg, report, warn, source, number, blank):
    w, h = size
    cover = spec["role"] in ("cover", "title", "封面")
    visual_type = next((k for k in VISUALS if spec.get(k)), None)
    strict = cfg.get("strict_layout", False)

    def issue(message):
        if strict:
            raise ValueError(f"{spec['id']}: strict_layout: {message}")
        warn(message)

    labels = [_label(ph) for ph in slide.slide_layout.placeholders]
    for option, kind in (("footer", PH.FOOTER), ("page_numbers", PH.SLIDE_NUMBER)):
        if cfg.get(option) and kind not in labels:
            issue(f"No placeholder for {option} in selected layout")
    # python-pptx skips latent layout placeholders. Activate only those requested.
    for ph in slide.slide_layout.placeholders:
        kind = _label(ph)
        if kind == PH.FOOTER and cfg.get("footer"):
            slide.shapes.clone_placeholder(ph)
            slide.placeholders[ph.placeholder_format.idx].text = cfg["footer"]
        elif kind == PH.SLIDE_NUMBER and cfg.get("page_numbers"):
            slide.shapes.clone_placeholder(ph)
            obj = slide.placeholders[ph.placeholder_format.idx]
            fld = OxmlElement("a:fld")
            fld.set("id", "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, str(spec["id"]))).upper() + "}")
            fld.set("type", "slidenum")
            t = OxmlElement("a:t")
            t.text = str(number)
            fld.append(t)
            obj.text_frame.paragraphs[0]._p.append(fld)
    slots = {}
    for k, key in {**cfg.get("slots", {}), **spec.get("slots", {})}.items():
        # python-pptx gives clones generic names. Resolve the layout name first.
        by_name = isinstance(key, str) and any(ph.name == key for ph in slide.slide_layout.placeholders)
        if by_name:
            layout_name = key
            key = _find(slide.slide_layout.placeholders, key).placeholder_format.idx
        slots[k] = _find(slide.placeholders, key)
        if by_name:
            slots[k].name = layout_name
        kind = _label(slots[k])
        if kind not in (BODY | TITLES | MEDIA) or (k != "visual" and kind in MEDIA):
            raise ValueError(f"Invalid placeholder type for {k}: {kind}")
        if (k == "title" and kind not in TITLES or k != "title" and kind in TITLES
                or k == "visual" and kind in MEDIA - SPECIAL[visual_type]):
            issue(f"Check {k} assigned to {kind} placeholder")
    boxes = {**cfg.get("boxes", {}), **spec.get("boxes", {})}
    unknown = (slots.keys() | boxes.keys()) - {"body", "title", "visual", "source"}
    if unknown:
        raise ValueError(f"Unknown slots/boxes: {sorted(unknown)}")

    def region(key, default):
        if key in boxes:
            return _rectangle(key, boxes[key], size)
        if key in slots:
            box = _geometry(slots[key])
            if None not in box and min(box[2:]) > 0:
                return box
            issue(f"Undefined {key} slot dimensions, using fallback region")
        elif not blank:
            issue(f"No {key} placeholder. Verify fallback region or specify boxes.{key}")
        return tuple(map(int, default))

    def choose(key, kinds):
        if key in slots:
            return
        taken = {s.shape_id for s in slots.values()}
        for s in slide.placeholders:
            if _label(s) in kinds and s.shape_id not in taken:
                slots[key] = s
                break

    if not blank:
        choose("title", TITLES)
        if spec.get("points"):
            choose("body", BODY)
        if visual_type:
            choose("visual", SPECIAL[visual_type])
            choose("visual", BODY)
    if len(set(x.shape_id for x in slots.values())) != len(slots):
        raise ValueError("Cannot share a placeholder between roles")
    report["slots"] = {k: v.placeholder_format.idx for k, v in slots.items()}
    title = region("title", (.065*w, (.25 if cover else .045)*h, .87*w, (.22 if cover else .16)*h))
    _write(slide, slots.get("title"), title, "title", [spec["title"]], cfg, report, warn, cover)
    top = max(title[1]+title[3]+.03*h, (.50 if cover else .26)*h)
    area = tuple(map(int, (.065*w, top, .87*w, .90*h - top)))
    body = region("body", area) if spec.get("points") else area
    if visual_type and spec.get("points") and "visual" not in slots and "visual" not in boxes:
        if strict and not blank:
            issue("Choose separate body and visual slots or specify both boxes")
        x, y, dx, dy = body
        if spec.get("image2") or spec.get("flow"):
            bh = int(min(.40*dy, max(.18*dy, Pt(len(spec["points"])*(cfg.get("body_pt", 23)*1.3+10)))))
            body = (x, y, dx, bh)
            visual = (x, y+bh+Pt(9), dx, dy-bh-Pt(9))
        elif blank:
            visual = (x, y, int(.595*dx), dy)
            body = (int(x+.635*dx), y, int(.365*dx), dy)
        else:
            body = (x, y, int(.365*dx), dy)
            visual = (int(x+.405*dx), y, int(.595*dx), dy)
        report["split"] = True
    elif visual_type:
        visual = region("visual", area)
    if spec.get("points"):
        _write(slide, slots.get("body"), body, "body", spec["points"], cfg, report, warn, cover)
    if visual_type:
        # Empty picture placeholders mask overlapping content in editing view.
        if "visual" in slots:
            e = slots["visual"].element
            e.getparent().remove(e)
        _visual(slide, visual, spec, root, cfg, report, warn)
    if "source" in boxes or "source" in slots or (blank and cfg.get("show_source", True)):
        source_width = .53 if blank and cfg.get("page_numbers") else .87
        if blank and cfg.get("footer") and "source" not in boxes:
            issue("Specify boxes.source to keep source clear of the footer")
        box = region("source", (.065*w, .932*h, source_width*w, .058*h))
        label = spec.get("source_line", source)
        _write(slide, slots.get("source"), box, "source", [label], cfg, report, warn)


def _notes(slide, spec, items, keep):
    if spec.get("preserve_notes"):
        if not keep or spec.get("replace_notes"):
            raise ValueError("preserve_notes requires original and excludes replace_notes")
        return
    tf = slide.notes_slide.notes_text_frame
    if tf is None:
        raise ValueError("Notes master lacks a notes body. Restore placeholder in a copy.")
    if not keep or spec.get("replace_notes"):
        tf.clear()

    def add(text, bold=False):
        if not text:
            return
        if isinstance(text, list):
            for item in text:
                add(item, bold)
            return
        p = tf.add_paragraph() if tf.text else tf.paragraphs[0]
        p.text = str(text)
        p.font.bold = bold
    if spec.get("notes") or spec.get("transition") or spec.get("uncertainty"):
        add("Notes", True)
    add(spec.get("notes"))
    add(spec.get("transition"))
    add(spec.get("uncertainty"))
    add("Sources", True)
    for e in items:
        add(f"[{e['id']}] " + " · ".join(str(s) for s in [
            e["source"], "p. " + str(e["page"]) if e.get("page") else "",
            e["locator"], e.get("condition")] if s))


def _retain_serialization(original, draft):
    """Keep original XML bytes if only serializer whitespace/declarations changed."""
    def normalized(blob):
        parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True)
        element = etree.fromstring(blob, parser)
        if element.getroottree().docinfo.doctype:
            raise ValueError("Unexpected XML doctype in presentation part")
        return etree.tostring(element, method="c14n")

    prefixes = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/", "ppt/slides/",
                "ppt/notesSlides/", "ppt/notesMasters/", "ppt/charts/")
    restored = {}
    with ZipFile(original) as src, ZipFile(draft) as new:
        for name in set(src.namelist()) & set(new.namelist()):
            if name.startswith(prefixes) and name.endswith((".xml", ".rels")):
                a, b = src.read(name), new.read(name)
                if a != b and normalized(a) == normalized(b):
                    restored[name] = a
        if not restored:
            return []
        amended = draft.with_suffix(".restored")
        with ZipFile(amended, "w", ZIP_DEFLATED) as dst:
            for info in new.infolist():
                name = info.filename
                dst.writestr(info, restored[name] if name in restored else new.read(info))
    os.replace(amended, draft)
    return sorted(restored)


def build(plan, root: Path, out: Path):
    root, out = Path(root), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    starter, template = plan.get("starter"), plan.get("template")
    path = starter or template
    prs = _load(root / path) if path else Presentation()
    if not path:
        prs.slide_width, prs.slide_height = Inches(40/3), Inches(7.5)
        prs._element.find(qn("p:sldSz")).set("type", "screen16x9")
    size = (prs.slide_width, prs.slide_height)
    report = {"warnings": [], "slides": [], "size_emu": list(size), "dropped": []}
    masters = list(prs.slide_masters)
    if starter and template and (root / starter).resolve() != (root / template).resolve():
        masters = _masters(prs, _load(root / template))
        if not any(s.get("relayout") or not s.get("original") for s in plan["slides"]):
            report["warnings"].append("No slides assigned to imported template. Verify master requirement.")
    original = list(prs.slides)
    order = []
    evidence = {e["id"]: e for e in plan["evidence"]}
    for number, spec in enumerate(plan["slides"], 1):
        def warn(s):
            report["warnings"].append(f"{spec['id']}: {s}")
        row = {"id": spec["id"], "text": [], "edits": [], "original": spec.get("original")}
        cfg = {**plan.get("constraints", {}), **spec.get("style", {}), "_template": bool(path)}
        visual = _validate(spec, cfg)
        items = [evidence[e] for e in spec["evidence"]]
        groups = {}
        for e in items:
            groups.setdefault((e["source"], e.get("page")), []).append(e["locator"])
        source = "   ·   ".join(
            f"{name}  p.{page}   " + " / ".join(dict.fromkeys(locs))
            for (name, page), locs in groups.items())
        master = _index(masters, spec.get("master", 0), "master")
        if spec.get("original") is not None:
            if not starter or type(spec["original"]) is not int or not 1 <= spec["original"] <= len(original):
                raise ValueError("original requires a valid 1-based starter page")
            slide = original[spec["original"]-1]
            if spec.get("relayout"):
                new = _pick(master, spec)
                idx = {ph.placeholder_format.idx: _label(ph) for ph in new.placeholders}
                for ph in slide.placeholders:
                    if ph.placeholder_format.idx not in idx:
                        raise ValueError(f"Layout lacks starter slot {ph.placeholder_format.idx}")
                    if idx[ph.placeholder_format.idx] != _label(ph):
                        raise ValueError(f"Incompatible starter slot type {ph.placeholder_format.idx}")
                rid = next(r.rId for r in slide.part.rels.values() if r.reltype == RT.SLIDE_LAYOUT)
                slide.part.drop_rel(rid)
                slide.part.relate_to(new.part, RT.SLIDE_LAYOUT)
            _patch(slide, spec, root, row)
            if visual:
                coords = spec.get("boxes", {}).get("visual")
                if coords is None:
                    raise ValueError("Adding a visual to an original requires boxes.visual")
                _visual(slide, _rectangle("visual", coords, size), spec, root, cfg, row, warn)
        else:
            if spec.get("edits"):
                raise ValueError("edits requires original")
            layout = _pick(master, spec) if path else prs.slide_layouts[6]
            slide = prs.slides.add_slide(layout)
            _compose(slide, spec, root, size, cfg, row, warn, source, number, not path)
        if slide.slide_id in order:
            raise ValueError("Duplicate starter page. Specify each original only once.")
        order.append(slide.slide_id)
        row["layout"] = slide.slide_layout.name
        row["master"] = str(slide.slide_layout.slide_master.part.partname)
        _notes(slide, spec, items, bool(spec.get("original")))
        report["slides"].append(row)
    if not order:
        raise ValueError("Empty plan")
    ids = prs.slides._sldIdLst
    by_id = {e.id: e for e in ids}
    for i, slide in enumerate(original, 1):
        if slide.slide_id not in order:
            if starter and not plan.get("allow_drop"):
                raise ValueError(f"Missing starter slide {i}. Add it or set allow_drop after review.")
            item = by_id[slide.slide_id]
            prs.part.drop_rel(item.rId)
            ids.remove(item)
            report["dropped"].append(i)
    for slide_id in order:
        ids.append(by_id[slide_id])
    final = out / "presentation.pptx"
    if any(x and (root / x).resolve() == final.resolve() for x in (starter, template)):
        raise ValueError("Use a separate output directory")
    with tempfile.TemporaryDirectory(dir=out, prefix="draft-") as directory:
        tmp = Path(directory) / "deck.pptx"
        prs.save(tmp)
        if path:
            report["preserved_xml_parts"] = _retain_serialization(root / path, tmp)
        if len(Presentation(tmp).slides) != len(order):
            raise ValueError("Saved slide count mismatch")
        os.replace(tmp, final)
    return report
