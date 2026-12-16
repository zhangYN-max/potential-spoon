"""Render an evidence-bound plan. No inference, downloads or edits to originals."""
from __future__ import annotations

import io
import os
import re
import unicodedata
import uuid
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import PP_PLACEHOLDER as PH, MSO_SHAPE_TYPE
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


def _pick(master, spec):
    layouts = master.slide_layouts
    if "layout" in spec:
        return layouts[spec["layout"]]
    cover = spec.get("role") in ("cover", "title", "封面")
    visual = any(spec.get(k) for k in ("image", "chart", "table"))

    def score(layout):
        labels = [_label(p) for p in layout.placeholders]
        slots = sum(t in BODY for t in labels)
        media = sum(t in MEDIA for t in labels)
        return (5 * any(t in TITLES for t in labels)
                + (5 if cover else -5) * (PH.CENTER_TITLE in labels or PH.SUBTITLE in labels)
                - 3 * abs(slots + media - (int(bool(spec.get("points"))) + int(visual)))
                - 4 * (media > 0 and not visual) - 6 * (not slots and bool(spec.get("points"))))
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
    default = (40 if cover else 31) if title else 21 if body else 12
    size = start = float(cfg.get(role + "_pt", inherited or default))
    floor = float(cfg.get("min_pt", 16)) if title or body else size
    if size < floor:
        warn(f"{role} {size} pt below specified minimum {floor} pt")
    gap = float(cfg.get("gap_pt", 12 if body else 0))

    def fits():
        ems = width / size - (1.2 if body and not auto else 0)
        n = sum(_lines(x, ems) for x in lines)
        return n * size * 1.22 + (len(lines)-1) * gap <= height and all(
            _estimate(x) <= ems for s in lines for x in re.findall("[a-zA-Z0-9._%+-]+", s))
    while not fits() and size > floor and not cfg.get("fixed_size"):
        size = max(size - 1, floor)
    if not fits():
        warn(f"{role} may overflow at {size:g} pt. Shorten, split or reassign slot.")
    report["text"].append(dict(role=role, name=shape.name, initial_pt=start, final_pt=size))
    for i, line in enumerate(lines):
        p = tf.add_paragraph() if i else tf.paragraphs[0]
        p.text = line
        p.font.size = Pt(size)
        if auto or body:
            p.space_before = Pt(0)
            p.space_after = Pt(gap if i < len(lines)-1 else 0)
        _face(p.font, cfg.get("font"))
        if auto:
            p.font.bold = title
            p.font.color.rgb = RGBColor.from_string(
                cfg.get("ink" if title or body else "muted", "142E45" if title or body else "365F67"))
    return shape


def _table(slide, box, rows, cfg, warn):
    n, m = len(rows), len(rows[0])
    if not m or any(len(r) != m for r in rows):
        raise ValueError("table must be a nonempty rectangular matrix including header")
    obj = slide.shapes.add_table(n, m, *map(int, box))
    obj.name = "P2D.table"
    tab = obj.table
    pt = float(cfg.get("table_pt", max(cfg.get("min_pt", 16), 16)))
    widths = [max(4, max(_estimate(r[j]) for r in rows)) ** .75 for j in range(m)]
    for j, col in enumerate(tab.columns):
        col.width = int(box[2] * widths[j] / sum(widths))
    heights = []
    for i, row in enumerate(rows):
        lines = 1
        for j, v in enumerate(row):
            cell = tab.cell(i, j)
            cell.text = str(v)
            cell.margin_top = cell.margin_bottom = Pt(4)
            cell.margin_left = cell.margin_right = Pt(6)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            width = (tab.columns[j].width / 12700 - 12) / pt
            lines = max(lines, _lines(str(v), width))
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(
                cfg.get("accent", "175660") if i == 0 else ("F0F5F6" if i%2 else "FFFFFF"))
            for p in cell.text_frame.paragraphs:
                p.font.size, p.font.bold = Pt(pt), i == 0
                _face(p.font, cfg.get("font"))
                p.font.color.rgb = RGBColor.from_string("FFFFFF" if i == 0 else "142E45")
                p.alignment = PP_ALIGN.LEFT if not j else PP_ALIGN.RIGHT
        heights.append((pt * 1.25 * lines + 8)*12700)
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
    types = dict(bar=XL_CHART_TYPE.BAR_CLUSTERED, column=XL_CHART_TYPE.COLUMN_CLUSTERED,
                 line=XL_CHART_TYPE.LINE_MARKERS)
    obj = slide.shapes.add_chart(types[data["type"]], *map(int, box), d)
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


def _visual(slide, box, spec, root, cfg, report, warn):
    image = spec.get("image")
    caption = image.get("caption") if image else spec.get("caption")
    x, y, w, h = box
    if caption:
        gap = int(Pt(cfg.get("caption_pt", 12) * 3))
        cap = _write(slide, None, (x, y+h-gap, w, gap), "caption", [caption], cfg, report, warn)
        h -= gap + Pt(3)
    if min(w, h) < Pt(10):
        raise ValueError("Insufficient visual slot. Select a larger layout.")
    if image:
        path = root / image["path"]
        with Image.open(path) as im:
            iw, ih = im.size
        s = min(w/iw, h/ih)
        px, py = int(iw*s), int(ih*s)
        pic = slide.shapes.add_picture(str(path), int(x+(w-px)/2), int(y+(h-py)/2), px, py)
        pic.name = "P2D.image"
        pic._element.nvPicPr.cNvPr.set("descr", image.get("alt") or caption or str(image["evidence"]))
        if s > 914400/90:
            warn("Image below 90 effective ppi. Inspect axis labels or re-export crop.")
    elif spec.get("table"):
        used = _table(slide, (x, y, w, h), spec["table"], cfg, warn)
        if caption:
            cap.top = int(y + min(used + Pt(9), h + Pt(3)))
    else:
        _chart(slide, (x, y, w, h), spec["chart"], cfg)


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


def _patch(slide, spec, root, report):
    """Keep unmodified shapes and runs. Never implicitly rewrite starter text."""
    for key, value in spec.get("edits", {}).items():
        shape = _find(_flatten(slide.shapes), key)
        if isinstance(value, dict) and "cell" in value:
            tf = shape.table.cell(*value["cell"]).text_frame
            value = value["text"]
        elif isinstance(value, dict) and "image" in value:
            image, rid = slide.part.get_or_add_image_part(str(root / value["image"]))
            blip = shape.element.xpath("./p:blipFill/a:blip")[0]
            blip.set(qn("r:embed"), rid)
            report["edits"].append({"shape": key, "image": value["image"]})
            continue
        elif shape.has_text_frame:
            tf = shape.text_frame
        else:
            raise ValueError(f"{key} is not a text frame")
        before = tf.text
        if isinstance(value, dict):
            needle, replacement = value["find"], value["replace"]
            runs = [r for p in tf.paragraphs for r in p.runs if needle in r.text]
            if not needle or before.count(needle) != 1 or len(runs) != 1:
                raise ValueError(f"{key} requires a unique match within one run")
            runs[0].text = runs[0].text.replace(needle, replacement)
        else:
            lines = value.split("\n")
            for j, line in enumerate(lines):
                p = tf.paragraphs[j] if j < len(tf.paragraphs) else tf.add_paragraph()
                if p.text == line:
                    continue
                if p.runs and not p._p.xpath("./a:br|./a:fld"):
                    p.runs[0].text = line
                    for run in p.runs[1:]:
                        p._p.remove(run._r)
                else:
                    p.text = line
            for p in tf.paragraphs[len(lines):]:
                p._p.getparent().remove(p._p)
        report["edits"].append({"shape": key, "before": before, "after": tf.text})


def _compose(slide, spec, root, size, cfg, report, warn, source, number, blank):
    w, h = size
    cover = spec["role"] in ("cover", "title", "封面")
    has_visual = any(spec.get(k) for k in ("image", "table", "chart"))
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
    slots = {k: _find(slide.placeholders, key) for k, key in
             {**cfg.get("slots", {}), **spec.get("slots", {})}.items()}
    boxes = {**cfg.get("boxes", {}), **spec.get("boxes", {})}

    def region(key, default):
        if key in boxes:
            x, y, dx, dy = boxes[key]
            if min(x, y) < 0 or min(dx, dy) <= 0 or max(x+dx, y+dy) > 1.00001:
                raise ValueError(f"{key} rectangle outside slide")
            return tuple(map(int, (x*w, y*h, dx*w, dy*h)))
        if key in slots:
            box = _geometry(slots[key])
            if None not in box and min(box[2:]) > 0:
                return box
            warn(f"Undefined {key} slot dimensions, using fallback region")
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
        if has_visual:
            choose("visual", MEDIA)
            choose("visual", BODY)
    if len(set(x.shape_id for x in slots.values())) != len(slots):
        raise ValueError("Cannot share a placeholder between roles")
    report["slots"] = {k: v.placeholder_format.idx for k, v in slots.items()}
    title = region("title", (.065*w, (.20 if cover else .045)*h, .87*w, (.29 if cover else .16)*h))
    _write(slide, slots.get("title"), title, "title", [spec["title"]], cfg, report, warn, cover)
    top = max(title[1]+title[3]+.04*h, (.53 if cover else .26)*h)
    body = region("body", (.065*w, top, .87*w, .915*h - top))
    if has_visual and spec.get("points") and "visual" not in slots and "visual" not in boxes:
        x, y, dx, dy = body
        body = (x, y, int(.365*dx), dy)
        visual = (int(x+.405*dx), y, int(.595*dx), dy)
        report["split"] = True
    else:
        visual = region("visual", body)
    if spec.get("points"):
        _write(slide, slots.get("body"), body, "body", spec["points"], cfg, report, warn, cover)
    if has_visual:
        # Empty picture placeholders mask overlapping content in editing view.
        if "visual" in slots:
            e = slots["visual"].element
            e.getparent().remove(e)
        _visual(slide, visual, spec, root, cfg, report, warn)
    if "source" in boxes or "source" in slots or (blank and cfg.get("show_source", True)):
        box = region("source", (.065*w, .932*h, .87*w, .058*h))
        label = spec.get("source_line", source)
        if blank and not cfg.get("page_numbers"):
            label = f"{number:02d}    {label}"
        _write(slide, slots.get("source"), box, "source", [label], cfg, report, warn)


def _notes(slide, spec, items, keep):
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
        if sum(bool(spec.get(k)) for k in ("image", "table", "chart")) > 1:
            raise ValueError(f"{spec['id']}: choose one primary visual, split the page or use starter edits")
        row = {"id": spec["id"], "text": [], "edits": [], "original": spec.get("original")}
        cfg = {**plan.get("constraints", {}), **spec.get("style", {})}
        items = [evidence[e] for e in spec["evidence"]]
        groups = {}
        for e in items:
            groups.setdefault((e["source"], e.get("page")), []).append(e["locator"])
        source = "   ·   ".join(
            f"{name}  p.{page}   " + " / ".join(dict.fromkeys(locs))
            for (name, page), locs in groups.items())
        master = masters[spec.get("master", 0)]
        if spec.get("original") is not None:
            if not starter or not 1 <= spec["original"] <= len(original):
                raise ValueError("original requires a valid 1-based starter page")
            slide = original[spec["original"]-1]
            if spec.get("relayout"):
                new = _pick(master, spec)
                idx = {ph.placeholder_format.idx for ph in new.placeholders}
                for ph in slide.placeholders:
                    if ph.placeholder_format.idx not in idx:
                        raise ValueError(f"Layout lacks starter slot {ph.placeholder_format.idx}")
                rid = next(r.rId for r in slide.part.rels.values() if r.reltype == RT.SLIDE_LAYOUT)
                slide.part.drop_rel(rid)
                slide.part.relate_to(new.part, RT.SLIDE_LAYOUT)
            _patch(slide, spec, root, row)
            if any(spec.get(k) for k in ("image", "table", "chart")):
                box = spec["boxes"]["visual"]
                _visual(slide, tuple(int(b*d) for b, d in zip(box, size*2)), spec, root, cfg, row, warn)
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
    tmp = out / ".draft.pptx"
    final = out / "presentation.pptx"
    if any(x and (root / x).resolve() in {tmp.resolve(), final.resolve()} for x in (starter, template)):
        raise ValueError("Use a separate output directory")
    prs.save(tmp)
    if len(Presentation(tmp).slides) != len(order):
        raise ValueError("Saved slide count mismatch")
    os.replace(tmp, final)
    return report
