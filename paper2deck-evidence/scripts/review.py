"""Reopen serialized slides and inspect a real export. No Office state is assumed."""
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from copy import deepcopy
from zipfile import ZipFile


def _run(*args, timeout=30):
    proc = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout, check=False)
    text = proc.stdout.decode("utf-8", "replace")
    if proc.returncode:
        raise RuntimeError((proc.stderr.decode("utf-8", "replace") or text
                            or f"exit {proc.returncode}")[-350:])
    return text


def _compact(s):
    # Folding whitespace, soft hyphens and ligatures is for line-wrap checks only.
    return re.sub(r"[\s\u00ad\u200b]", "", unicodedata.normalize("NFKC", str(s)))


def _family(s):
    s = re.sub(r"^[A-Z]{6}\+", "", s)
    return re.sub(r"[^a-z0-9\u3400-\u9fff]", "", s.lower())


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _export(src, pdf, report):
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        report["warnings"].append("No LibreOffice on PATH. Export externally and run review with render=False.")
        return False
    with tempfile.TemporaryDirectory(prefix="render-", dir=src.parent) as t:
        tmp = Path(t)
        report["renderer"] = _run(exe, "--version", timeout=10).strip()
        _run(exe, "-env:UserInstallation=" + (tmp / "profile").as_uri(),
             "--headless", "--norestore", "--convert-to", "pdf:impress_pdf_Export",
             "--outdir", tmp, src, timeout=90)
        product = tmp / pdf.name
        if not product.is_file() or not product.stat().st_size:
            raise RuntimeError("Office did not emit a PDF")
        product.replace(pdf)
    return True


def _shapes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    for sh in shapes:
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shapes(sh.shapes)
        else:
            yield sh


def _workbook(chart, data):
    """Check the single-sheet CategoryChartData workbook, including missing points."""
    from lxml import etree
    from xlsxwriter.utility import xl_rowcol_to_cell
    blob = chart.part.chart_workbook.xlsx_part.blob
    with ZipFile(io.BytesIO(blob)) as z:
        def xml(name):
            return etree.fromstring(z.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
        sheets = xml("xl/workbook.xml").findall("{*}sheets/{*}sheet")
        if len(sheets) != 1:
            raise ValueError("expected exactly one worksheet")
        tab = sheets[0].get("name")
        strings = ["".join(si.itertext()) for si in xml("xl/sharedStrings.xml")] if (
            "xl/sharedStrings.xml" in z.namelist()) else []
        sheet = xml("xl/worksheets/sheet1.xml")
        cells = {}
        for c in sheet.findall(".//{*}c"):
            v = c.findtext("{*}v")
            if c.find("{*}f") is not None:
                raise ValueError("unexpected formula in " + c.get("r"))
            if c.get("t") == "inlineStr":
                cells[c.get("r")] = "".join(c.find("{*}is").itertext())
            elif v is not None:
                cells[c.get("r")] = strings[int(v)] if c.get("t") == "s" else float(v)
    columns = [[None, *data["categories"]]] + [
        [s["name"], *s["values"]] for s in data["series"]]
    for j, column in enumerate(columns):
        for i, val in enumerate(column):
            addr = xl_rowcol_to_cell(i, j)
            got = cells.pop(addr, None)
            if isinstance(got, float) and isinstance(val, (float, int)) and math.isclose(got, val, rel_tol=1e-15):
                continue
            if got != val:
                raise ValueError(f"{addr} expected {val!r}, got {got!r}")
    if cells:
        raise ValueError("unexpected data outside chart range: " + ", ".join(list(cells)[:8]))
    # Cached numbers and workbook contents may both look correct while a formula
    # points to another series. Check where Office will reload the plotted values.
    n = len(data["categories"])
    series = chart._element.xpath("./c:chart/c:plotArea/*/c:ser")
    if len(series) != len(data["series"]):
        raise ValueError("unexpected number of series")
    for j, ser in enumerate(series, 1):
        for kind, col, first, last in (("tx", j, 0, 0), ("cat", 0, 1, n), ("val", j, 1, n)):
            refs = ser.xpath(f"./c:{kind}/*/c:f/text()")
            start, end = (xl_rowcol_to_cell(r, col) for r in (first, last))
            ref = refs[0] if len(refs) == 1 else ""
            name, _, span = ref.rpartition("!")
            if (name not in (tab, "'" + tab.replace("'", "''") + "'") or
                    span.replace("$", "").upper() not in ([start] if first == last else []) + [start + ":" + end]):
                raise ValueError(f"series {j} {kind} references {ref!r}, expected {tab}!{start}:{end}")
    return hashlib.sha256(blob).hexdigest()


def _chart_values(obj, data, row, page, error, warn):
    """Check native plotted series rather than relying on their visible labels."""
    try:
        from pptx.enum.chart import XL_CHART_TYPE as CT
        chart = obj.chart
        kind = {"bar": CT.BAR_CLUSTERED, "column": CT.COLUMN_CLUSTERED, "line": CT.LINE_MARKERS}
        row["chart_type"] = chart.chart_type.name
        if chart.chart_type != kind[data["type"]]:
            error(page + "chart type differs from plan")
        axis = chart.value_axis
        unit = axis.axis_title.text_frame.text if axis.has_title else ""
        row["chart_unit"] = unit
        if unit != (data.get("unit") or ""):
            error(page + "chart axis unit differs from plan")
        lo, hi = axis.minimum_scale, axis.maximum_scale
        row["axis_limits"] = [lo, hi]
        points = [x for s in data["series"] for x in s["values"] if x is not None]
        if points and ((lo is not None and min(points) < lo) or (hi is not None and max(points) > hi)):
            error(page + "chart axis excludes planned values")
        if data["type"] != "line" and ((lo is not None and lo > 0) or (hi is not None and hi < 0)):
            warn(page + "check truncated bar baseline")
        if not chart.has_legend:
            warn(page + "check missing chart legend")
        row["chart_values"] = [{"name": s.name, "values": list(s.values)} for s in chart.series]
        row["chart_categories"] = [cat.label for cat in chart.plots[0].categories]
        if [str(x) for x in data["categories"]] != row["chart_categories"]:
            error(page + "category labels differ from plan")
        if len(data["series"]) != len(chart.series):
            error(page + "series count differs from plan")
        for a, b in zip(row["chart_values"], data["series"]):
            if a["name"] != b["name"] or a["values"] != b["values"]:
                error(page + "native chart series differs from plan: " + b["name"])
    except Exception as exc:
        error(page + "chart cache could not be checked: " + str(exc))
    try:
        row["chart_workbook_sha256"] = _workbook(obj.chart, data)
    except Exception as exc:
        error(page + "embedded workbook mismatch or unreadable: " + str(exc))
    labels = [str(v) for v in data["categories"]] + [s["name"] for s in data["series"]]
    return labels + ([data["unit"]] if data.get("unit") else [])


def _lines(value):
    return str(value).replace("\v", "\n").replace("\r\n", "\n")


def _notes_check(slide, spec, items, row, page, error, warn):
    frame = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    notes = _lines(frame.text) if frame else ""
    row["notes_characters"] = len(notes.strip())
    if spec.get("original") and spec.get("preserve_notes"):
        # compare_starter checks exact notes against the original, even when both are empty.
        row["notes_mode"] = "preserve"
        if not notes.strip():
            warn(page + "preserved page has no native notes; verify the task permits this")
        return
    if not notes.strip():
        error(page + "no native notes")
        return
    fields = [spec.get(k) for k in ("notes", "transition", "uncertainty")]
    expected = ["Notes"] if any(fields) else []
    for value in fields:
        expected.extend(_lines(v) for v in (value if isinstance(value, list) else [value]) if v)
    expected.append("Sources")
    refs = []
    for e in items:
        parts = [e["source"], "p. " + str(e["page"]) if e.get("page") else "",
                 e["locator"], e.get("condition")]
        refs.append(f"[{e['id']}] " + " · ".join(str(v) for v in parts if v))
    row["notes_sources"] = [s for s in notes.splitlines() if s.startswith("[")]
    suffix = _lines("\n".join(expected + refs))
    if notes != suffix and not (spec.get("original") and not spec.get("replace_notes")
                                and notes.endswith("\n" + suffix)):
        error(page + "native notes differ from plan (talk, transition, uncertainty or source locator)")


def _authored_text(slide, spec, cfg, items, idx, page, error, warn, blank):
    slots = {**cfg.get("slots", {}), **spec.get("slots", {})}
    boxes = {**cfg.get("boxes", {}), **spec.get("boxes", {})}
    frames = [s for s in slide.shapes if s.has_text_frame and s.text]
    def check(role, text):
        key = slots.get(role)
        if key is not None:
            candidates = [s for s in frames if s.is_placeholder and
                          key in (s.name, s.placeholder_format.idx, f"#{s.shape_id}")]
        else:
            candidates = [s for s in frames if s.name == "P2D." + role]
            if not candidates:
                candidates = [s for s in frames if s.is_placeholder]
        if not any(_lines(s.text) == _lines(text) for s in candidates):
            error(page + "missing native text or changed " + role + ": " + text[:72])
    check("title", spec.get("title", ""))
    if spec.get("points"):
        check("body", "\n".join(spec["points"]))
    if "source" in boxes or "source" in slots or (blank and cfg.get("show_source", True)):
        groups = {}
        for e in items:
            groups.setdefault((e["source"], e.get("page")), []).append(e["locator"])
        label = spec.get("source_line", "   ·   ".join(
            f"{name}  p.{number}   " + " / ".join(dict.fromkeys(locators))
            for (name, number), locators in groups.items()))
        check("source", label)
    if cfg.get("footer") and not any(s.text == cfg["footer"] for s in frames):
        warn(page + "requested footer not found as slide text, check master")


def _visual_check(spec, objs, row, root, page, error, warn):
    from pptx.enum.shapes import MSO_SHAPE_TYPE as ST
    def find(name):
        found = [s for s in objs if s.name == "P2D." + name]
        if len(found) != 1:
            error(page + f"expected one P2D.{name}, found {len(found)}")
            return None
        return found[0]
    def check(name, value):
        obj = find(name)
        if obj is not None and (not obj.has_text_frame or _lines(obj.text) != _lines(value)):
            error(page + "wrong native text on P2D." + name)
    for feature in ("chart", "table"):
        if spec.get(feature):
            obj = find(feature)
            if obj is not None and not getattr(obj, "has_" + feature):
                error(page + "missing native " + feature)
    if spec.get("image2") and not spec.get("image"):
        error(page + "image2 needs image")
    for suffix in ("", "2"):
        key = "image" + suffix
        data = spec.get(key)
        if not data:
            continue
        obj = find(key)
        if obj is not None:
            if not hasattr(obj, "image"):
                error(page + "missing native picture " + key)
            else:
                digest = hashlib.sha256(obj.image.blob).hexdigest()
                row[key + "_sha256"] = digest
                if root is not None and digest != _digest(root / data["path"]):
                    error(page + "embedded picture differs from " + key)
                nv = obj.element.xpath("./p:nvPicPr/p:cNvPr")[0]
                ref = nv.get("title")
                if ref != str(data["evidence"]):
                    error(page + key + " evidence label mismatch")
                if nv.get("descr") != (data.get("alt") or data.get("caption")):
                    error(page + key + " description mismatch")
                if any(abs(getattr(obj, "crop_" + edge)) > .0001 for edge in
                       ("left", "top", "right", "bottom")):
                    warn(page + key + " picture cropped; check axes and labels")
        if data.get("caption"):
            check("caption" + suffix, data["caption"])
    if not spec.get("image") and spec.get("caption") and any(
            spec.get(k) for k in ("chart", "table", "flow")):
        check("caption", spec["caption"])
    if spec.get("flow"):
        row["flow_nodes"] = sum(s.name.startswith("P2D.flow.") for s in objs)
        row["flow_connectors"] = sum(s.name.startswith("P2D.connector.") for s in objs)
        if (row["flow_nodes"], row["flow_connectors"]) != (len(spec["flow"]), len(spec["flow"])-1):
            error(page + "wrong native flow shape counts")
        nodes = {s.name: str(s.shape_id) for s in objs if s.name.startswith("P2D.flow.")}
        for j, value in enumerate(spec["flow"]):
            check(f"flow.{j}", value)
            if j:
                obj = find(f"connector.{j-1}")
                if obj is not None:
                    ports = [obj.element.xpath(f".//a:{tag}/@id") for tag in ("stCxn", "endCxn")]
                    if obj.shape_type != ST.LINE or ports != [
                            [nodes.get(f"P2D.flow.{k}")] for k in (j-1, j)]:
                        error(page + f"wrong native connector {j-1} or endpoint")


def _inspect(slide, spec, idx, report, size, cfg, items, blank, root):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    row = {"page": idx, "id": spec.get("id"), "layout": slide.slide_layout.name,
           "text_shapes": 0, "charts": 0, "tables": 0, "images": 0,
           "master": str(slide.slide_layout.slide_master.part.partname),
           "layout_part": str(slide.slide_layout.part.partname),
           "font_names": [], "font_sizes_pt": [], "shape_checks": []}
    report["slides"].append(row)
    warn, error = report["warnings"].append, report["errors"].append
    page = f"p{idx} "
    min_pt = cfg.get("min_pt")
    expected, boxes, names, pts = [], [], set(), set()
    objects = list(_shapes(slide.shapes))
    top_level = {s.shape_id for s in slide.shapes}
    if len(top_level) < len(slide.shapes):
        warn(page + "duplicate shape IDs")
    if slide._element.get("show") in ("false", "0"):
        warn(page + "hidden slide, verify playback and PDF page mapping")
    for obj in objects:
        frames = []
        if obj.has_table:
            row["tables"] += 1
            frames = [c.text_frame for c in obj.table.iter_cells() if not c.is_spanned]
            if spec.get("table") and obj.name == "P2D.table":
                actual = [[c.text for c in r.cells] for r in obj.table.rows]
                if actual != [[str(v) for v in r] for r in spec["table"]]:
                    error(page + "saved table cells differ from plan")
        elif obj.has_chart:
            row["charts"] += 1
            if obj.name == "P2D.chart" and spec.get("chart"):
                expected.extend(_chart_values(obj, spec["chart"], row, page, error, warn))
        elif obj.shape_type == MSO_SHAPE_TYPE.PICTURE or obj.element.tag.endswith("}pic"):
            row["images"] += 1
        elif obj.has_text_frame and obj.text.strip():
            row["text_shapes"] += 1
            frames = [obj.text_frame]
        else:
            continue
        values = [f.text for f in frames if f.text.strip()]
        expected.extend(values)
        sizes = []
        for frame in frames:
            for p in frame.paragraphs:
                for font in [p.font] + [r.font for r in p.runs]:
                    if font.name and not font.name.startswith("+"):
                        names.add(font.name)
                    if font.size:
                        sizes.append(round(font.size.pt, 2))
        pts.update(sizes)
        if sizes and min_pt and min(sizes) < min_pt and obj.name not in (
                "P2D.source", "P2D.caption", "P2D.caption2"):
            warn(f"{page}{obj.name} has {min(sizes)} pt < {min_pt} pt")
        # Group children use nested transforms. Inspect their content but don't
        # interpret local coordinates as slide coordinates.
        if obj.shape_id not in top_level:
            continue
        geom = (obj.left, obj.top, obj.width, obj.height)
        if None in geom or obj.rotation:
            warn(f"{page}{obj.name} geometry needs visual review")
            continue
        x, y, w, h = (round(v / 12700, 2) for v in geom)
        row["shape_checks"].append({"name": obj.name, "id": obj.shape_id,
                                    "xywh_pt": [x, y, w, h]})
        if w <= 0 or h <= 0 or min(x, y) < -1 or x+w > size[0]+1 or y+h > size[1]+1:
            warn(f"{page}{obj.name} outside slide or degenerate")
            continue
        for name, x0, y0, w0, h0 in boxes:
            dx = min(x+w, x0+w0) - max(x, x0)
            dy = min(y+h, y0+h0) - max(y, y0)
            if min(dx, dy) > 1.5 and dx*dy > .04 * min(w*h, w0*h0):
                warn(f"{page}possible overlap: {name} / {obj.name} ({dx:.0f}x{dy:.0f} pt)")
        boxes.append((obj.name, x, y, w, h))
    row["font_names"], row["font_sizes_pt"] = sorted(names), sorted(pts)
    if not (row["text_shapes"] or row["tables"] or row["charts"]):
        warn(page + "no native text, chart or table found")
    if not spec.get("original"):
        _authored_text(slide, spec, cfg, items, idx, page, error, warn, blank)
    else:
        for name, value in (spec.get("edits") or {}).items():
            matches = [s for s in objects if name in (s.name, f"#{s.shape_id}")]
            if len(matches) != 1:
                error(page + "edited shape missing or ambiguous: " + name)
                continue
            obj = matches[0]
            if isinstance(value, str):
                if not obj.has_text_frame or _lines(value) != _lines(obj.text):
                    error(page + "saved edit differs for " + name)
            elif "find" in value:
                if not obj.has_text_frame or _lines(value["replace"]) not in _lines(obj.text):
                    error(page + "missing replacement in " + name)
            elif "paragraph" in value:
                n = value["paragraph"]
                if (not obj.has_text_frame or not 0 <= n < len(obj.text_frame.paragraphs)
                        or _lines(obj.text_frame.paragraphs[n].text) != _lines(value["text"])):
                    error(page + f"wrong paragraph {n} in {name}")
            elif "cell" in value or "cells" in value:
                for item in value.get("cells", [value]):
                    r, c = item["cell"]
                    if (not obj.has_table or not 0 <= r < len(obj.table.rows)
                            or not 0 <= c < len(obj.table.columns)
                            or _lines(item["text"]) != _lines(obj.table.cell(r, c).text)):
                        error(page + f"wrong table edit at [{r},{c}] in {name}")
            elif "chart" in value:
                edited = row.setdefault("edited_charts", {}).setdefault(name, {})
                if not obj.has_chart:
                    error(page + "missing native chart " + name)
                else:
                    expected.extend(_chart_values(obj, value["chart"], edited, page + name + " ", error, warn))
            elif "image" in value:
                digest = hashlib.sha256(obj.image.blob).hexdigest()
                row.setdefault("edited_images", {})[name] = digest
                if root is not None and digest != _digest(root / value["image"]):
                    error(page + "embedded replacement differs for " + name)
                nv = obj.element.xpath("./p:nvPicPr/p:cNvPr")[0]
                if value.get("evidence") and nv.get("title") != str(value["evidence"]):
                    error(page + "wrong replacement evidence label on " + name)
                desc = value.get("alt") or value.get("caption")
                if desc and nv.get("descr") != desc:
                    error(page + "wrong replacement description on " + name)
                if any(abs(getattr(obj, "crop_"+edge)) > .0001 for edge in ("left", "top", "right", "bottom")):
                    error(page + "replacement cropped on " + name)
                w, h = obj.image.size
                if obj.height and abs(obj.width * h / (obj.height * w) - 1) > .005:
                    error(page + "replacement aspect ratio changed on " + name)
    _visual_check(spec, objects, row, root, page, error, warn)
    _notes_check(slide, spec, items, row, page, error, warn)
    return expected


def _signature(element):
    from lxml import etree
    return hashlib.sha256(etree.tostring(element, method="c14n", exclusive=True)).hexdigest()


def _media(element, part):
    """Resolve actual image and external link targets, without following links."""
    result = []
    for key in sorted(set(element.xpath(".//@r:embed | .//@r:link | .//@r:id"))):
        if not key:
            continue
        if key not in part.rels:
            result.append((key, "missing"))
            continue
        rel = part.rels[key]
        if rel.is_external:
            result.append((key, rel.target_ref))
        elif rel.reltype.endswith(("/image", "/audio", "/video")):
            result.append((key, hashlib.sha256(rel.target_part.blob).hexdigest()))
    return result


def _layout_signature(layout):
    return _signature(layout._element), _media(layout._element, layout.part)


def _master_signature(master):
    # Import assigns new numeric layout IDs. Check the XML and referenced theme,
    # not collision-avoiding package paths or the reassigned numbers.
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    element = deepcopy(master._element)
    for child in element.xpath("./p:sldLayoutIdLst/p:sldLayoutId"):
        child.attrib.pop("id", None)
    return (_signature(element), _media(element, master.part), [hashlib.sha256(r.target_part.blob).hexdigest()
            for r in master.part.rels.values() if not r.is_external and r.reltype == RT.THEME])


def _check_template(slide, spec, idx, report, template):
    layout = slide.slide_layout
    master = template.slide_masters[spec.get("master", 0)]
    options = ([master.slide_layouts[spec["layout"]]] if "layout" in spec
               else list(master.slide_layouts))
    if _master_signature(layout.slide_master) != _master_signature(master):
        report["errors"].append(f"p{idx} master or theme differs from template")
    if not any(_layout_signature(layout) == _layout_signature(x) for x in options):
        report["errors"].append(f"p{idx} layout differs from template")


def _read_deck(plan, src, report, root=None):
    from pptx import Presentation, __version__
    with ZipFile(src) as z:
        bad = z.testzip()
        if bad:
            raise ValueError("invalid ZIP checksum: " + bad)
    prs = Presentation(str(src))
    report["reader"] = "python-pptx " + __version__
    report["size_pt"] = size = [round(n / 12700, 2) for n in (prs.slide_width, prs.slide_height)]
    specs = plan["slides"]
    refs = {e["id"]: e for e in plan.get("evidence", [])}
    base = plan.get("template") or plan.get("starter")
    template = None
    if base and (root is not None or Path(base).is_absolute()):
        from deck import _load
        template = _load((root or Path()) / base)
        if (prs.slide_width, prs.slide_height) != (template.slide_width, template.slide_height):
            report["errors"].append("Slide dimensions differ from template")
    if len(prs.slides) != len(specs) or not len(prs.slides):
        report["errors"].append(f"PPTX count {len(prs.slides)}, planned {len(specs)}")
    texts = []
    for n, slide in enumerate(prs.slides, 1):
        spec = specs[n-1] if n <= len(specs) else {}
        cfg = {**plan.get("constraints", {}), **spec.get("style", {})}
        items = [refs[k] for k in spec.get("evidence", [])]
        texts.append(_inspect(slide, spec, n, report, size, cfg, items, not base, root))
        if template is not None and (not spec.get("original") or spec.get("relayout")):
            _check_template(slide, spec, n, report, template)
    return texts


def _page_context(slide, additions):
    """Check background, transforms, stacking, hidden state, transitions and timing."""
    xml = deepcopy(slide._element)
    for node in xml.xpath(".//p:sp | .//p:pic | .//p:graphicFrame | .//p:cxnSp"):
        ids = node.xpath("./*/p:cNvPr/@id")
        if not ids or node.getparent() is None:
            continue
        if int(ids[0]) in additions:
            node.getparent().remove(node)
        else:
            # Contents are compared separately. Leave position in the tree and shape identity.
            node.clear()
            node.set("id", ids[0])
    return _signature(xml), _media(xml, slide.part)


def _protected_markup(obj, change):
    """Mask only the regions whose content can legitimately change."""
    xml = deepcopy(obj.element)
    if isinstance(change, str):
        for p in xml.xpath("./p:txBody/a:p"):
            p.getparent().remove(p)
    elif "paragraph" in change or "find" in change:
        index = change.get("paragraph")
        if index is None:
            # The caller resolves this against the source text before the replacement.
            index = change["_index"]
        xml.xpath("./p:txBody/a:p")[index].clear()
    elif "cell" in change or "cells" in change:
        for edit in change.get("cells", [change]):
            r, c = edit["cell"]
            body = xml.xpath(f".//a:tbl/a:tr[{r+1}]/a:tc[{c+1}]/a:txBody")
            for node in body:
                node.clear()
    elif "chart" in change:
        chart = deepcopy(obj.chart._element)
        for pt in chart.xpath(".//c:ser/c:val/c:numRef/c:numCache/c:pt"):
            pt.getparent().remove(pt)
        return _signature(xml), _signature(chart)
    return _signature(xml)


def _check_change(obj, new, change, prefix, errors):
    if any(getattr(obj, field) != getattr(new, field) for field in ("name", "shape_type")):
        errors.append(prefix + " edited object identity changed")
        return
    if isinstance(change, str):
        if not new.has_text_frame or _lines(new.text) != _lines(change):
            errors.append(prefix + " text replacement differs")
    elif "find" in change:
        if obj.text.count(change["find"]) != 1 or new.text != obj.text.replace(change["find"], change["replace"], 1):
            errors.append(prefix + " unexpected text outside replacement")
            return
        change = dict(change, _index=obj.text[:obj.text.index(change["find"])].count("\n"))
    elif "paragraph" in change:
        expected = [p.text for p in obj.text_frame.paragraphs]
        index = change["paragraph"]
        if change.get("expect", expected[index]) != expected[index]:
            errors.append(prefix + " original paragraph differs from expect")
        expected[index] = change["text"]
        if expected != [p.text for p in new.text_frame.paragraphs]:
            errors.append(prefix + " paragraph differs beyond requested edit")
            return
    elif "cell" in change or "cells" in change:
        values = [[c.text for c in r.cells] for r in obj.table.rows]
        for edit in change.get("cells", [change]):
            r, c = edit["cell"]
            if edit.get("expect", values[r][c]) != values[r][c]:
                errors.append(prefix + " original cell differs from expect")
            values[r][c] = edit["text"]
        if not new.has_table or values != [[c.text for c in r.cells] for r in new.table.rows]:
            errors.append(prefix + " table differs beyond requested edit")
    elif "image" in change:
        # The new picture may shrink, preserving its original centre and aspect ratio.
        for offset, extent in (("left", "width"), ("top", "height")):
            x, w = getattr(obj, offset), getattr(obj, extent)
            y, v = getattr(new, offset), getattr(new, extent)
            if v > w or abs((2*x + w) - (2*y + v)) > 2:
                errors.append(prefix + " replacement moved outside original frame or off centre")
                break
        return
    if _protected_markup(obj, change) != _protected_markup(new, change):
        errors.append(prefix + " protected formatting, geometry or chart structure changed")


def compare_starter(starter, final, plan):
    """Compare retained shapes, including tables that were intentionally not reauthored."""
    from pptx import Presentation
    before, after = Presentation(starter), Presentation(final)
    result = {"warnings": [], "errors": [], "pages": []}
    kept = [s["original"] for s in plan["slides"] if s.get("original")]
    result["dropped"] = sorted(set(range(1, len(before.slides)+1)) - set(kept))
    if result["dropped"] and not plan.get("allow_drop"):
        result["errors"].append("Unapproved dropped pages " + str(result["dropped"]))
    if len(set(kept)) != len(kept) or len(after.slides) != len(plan["slides"]):
        result["errors"].append("Duplicate starter pages or wrong final slide count")
    if (before.slide_width, before.slide_height) != (after.slide_width, after.slide_height):
        result["errors"].append("Canvas size differs from starter")
    with ZipFile(starter) as a, ZipFile(final) as b:
        parts = [n for n in a.namelist() if n.startswith(("ppt/theme/", "ppt/slideLayouts/", "ppt/slideMasters/"))]
        result["master_layout_theme_parts"] = len(parts)
        changed = [n for n in parts if n not in b.namelist() or a.read(n) != b.read(n)]
        result["changed_parts"] = changed
        if changed:
            result["warnings"].append("Inspect differences in master/layout/theme parts, including XML reserialization")
    for i, spec in enumerate(plan["slides"]):
        if not spec.get("original"):
            continue
        if i >= len(after.slides) or not 1 <= spec["original"] <= len(before.slides):
            result["errors"].append(spec["id"] + " missing starter page")
            continue
        a, b = before.slides[spec["original"]-1], after.slides[i]
        if a.slide_id != b.slide_id:
            result["errors"].append(spec["id"] + " wrong starter slide id")
        if not spec.get("relayout") and (a.slide_layout.part.partname != b.slide_layout.part.partname or
                _layout_signature(a.slide_layout) != _layout_signature(b.slide_layout) or
                _master_signature(a.slide_layout.slide_master) != _master_signature(b.slide_layout.slide_master)):
            result["errors"].append(spec["id"] + " unexpected starter layout, master or theme change")
        if spec.get("preserve_notes"):
            def frozen_notes(s):
                if s.has_notes_slide:
                    ns = s.notes_slide
                    return _signature(ns._element), _media(ns._element, ns.part)
            if frozen_notes(a) != frozen_notes(b):
                result["errors"].append(spec["id"] + " protected notes changed")
        elif a.has_notes_slide and not spec.get("replace_notes"):
            frame = a.notes_slide.notes_text_frame
            out_frame = b.notes_slide.notes_text_frame if b.has_notes_slide else None
            if frame and frame.text and (not out_frame or not out_frame.text.startswith(frame.text + "\n")):
                result["errors"].append(spec["id"] + " starter notes changed or removed")
        original, final_objects = list(_shapes(a.shapes)), list(_shapes(b.shapes))
        dest = {x.shape_id:x for x in final_objects}
        old_ids = {x.shape_id for x in original}
        if len(dest) != len(final_objects) or len(old_ids) != len(original):
            result["errors"].append(spec["id"] + " duplicate object identifiers")
        added = set(dest) - old_ids
        expected_names = ["P2D."+key for key in ("image","image2","table","chart") if spec.get(key)]
        if spec.get("flow"):
            for j in range(len(spec["flow"])):
                expected_names.append(f"P2D.flow.{j}")
                if j:
                    expected_names.append(f"P2D.connector.{j-1}")
        if spec.get("image") or (spec.get("caption") and expected_names):
            expected_names.append("P2D.caption")
        if spec.get("image2"):
            expected_names.append("P2D.caption2")
        if sorted(dest[j].name for j in added) != sorted(expected_names):
            result["errors"].append(spec["id"] + " added objects differ from requested visuals")
        if _page_context(a, set()) != _page_context(b, added):
            result["errors"].append(spec["id"] + " slide background, order, groups or playback changed")
        row = {"id":spec["id"], "original":spec["original"], "final":i+1,
               "source_xml_sha256":_signature(a._element), "final_xml_sha256":_signature(b._element),
               "added":["#"+str(j) for j in sorted(added)], "unchanged":[], "edited":[],
               "protected_differences":[], "native_tables":[]}
        for obj in original:
            ident = "#"+str(obj.shape_id)
            new = dest.get(obj.shape_id)
            if new is None:
                result["errors"].append(spec["id"]+" missing starter object "+ident)
                continue
            edits = spec.get("edits", {})
            if obj.name in edits or ident in edits:
                row["edited"].append(ident)
                change = edits.get(ident, edits.get(obj.name))
                prefix = spec["id"] + " " + ident
                _check_change(obj, new, change, prefix, result["errors"])
            elif (_signature(obj.element) == _signature(new.element)
                  and _media(obj.element, a.part) == _media(new.element, b.part)
                  and _linked_content(obj) == _linked_content(new)):
                row["unchanged"].append(ident)
            else:
                row["protected_differences"].append(ident)
                result["errors"].append(spec["id"]+" unrequested change "+ident)
            if new.has_table:
                row["native_tables"].append({"object":ident,"values":[[c.text for c in r.cells] for r in new.table.rows]})
        if len(row["edited"]) != len(spec.get("edits", {})):
            result["errors"].append(spec["id"] + " edits did not map one-to-one to starter objects")
        result["pages"].append(row)
    return result


def _linked_content(obj):
    """Shape XML alone cannot detect swapped relationship targets or changed chart data."""
    if obj.has_chart:
        chart = obj.chart
        workbook = chart.part.chart_workbook.xlsx_part
        return (_signature(chart._element), workbook.blob if workbook else None)
    if obj.element.tag.endswith("}pic"):
        return obj.image.blob if obj.element.xpath("./p:blipFill/a:blip/@r:embed") else None
    return None


def _page_detail(width, height, words, fonts=None):
    edge = []
    for x0, y0, x1, y1, value in words:
        margin = min(x0, y0, width-x1, height-y1)
        if margin < 1 and str(value).strip():
            edge.append({"text": str(value)[:60], "margin_pt": round(margin, 2)})
    return {"pdf_size_pt": [round(width, 2), round(height, 2)], "pdf_edge_text": edge,
            "pdf_fonts": sorted(set(fonts)) if fonts is not None else None}


def _poppler_fonts(pdf, *options):
    fonts, unembedded = set(), set()
    for line in _run("pdffonts", *options, pdf).splitlines()[2:]:
        cols = line.split()
        if len(cols) >= 6:
            fonts.add(cols[0])
            if cols[-5] == "no":
                unembedded.add(cols[0])
    return fonts, unembedded


def _unembedded_fonts(resources, seen=None):
    """Inspect page and nested Form resources via pdfminer's objects (pdfplumber fallback)."""
    from pdfminer.pdftypes import resolve1
    resources = resolve1(resources)
    if seen is None:
        seen = set()
    if id(resources) in seen:
        return set()
    seen.add(id(resources))
    missing = set()
    for key, ref in resolve1(resources.get("Font", {})).items():
        face = resolve1(ref)
        if "CharProcs" in face:  # Type 3 embeds its glyph programs directly.
            continue
        for entry in resolve1(face.get("DescendantFonts", [face])):
            font = resolve1(entry)
            desc = resolve1(font.get("FontDescriptor", {}))
            if not any(desc.get(k) for k in ("FontFile", "FontFile2", "FontFile3")):
                base = font.get("BaseFont", face.get("BaseFont", key))
                missing.add(str(getattr(base, "name", base)))
    for ref in resolve1(resources.get("XObject", {})).values():
        nested = resolve1(ref).get("Resources")
        if nested is not None:
            missing.update(_unembedded_fonts(nested, seen))
    return missing


def _read_pdf(pdf, tmp, details=None):
    """Return page texts, PDF font names, PNG paths, reader label, and embedding exceptions."""
    if details is None:
        details = []
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None
    if fitz is not None and hasattr(fitz, "open"):
        texts, fonts, paths, unembedded = [], set(), [], set()
        with fitz.open(pdf) as doc:
            if not doc.is_pdf or doc.needs_pass:
                raise ValueError("unreadable or encrypted PDF")
            for i, page in enumerate(doc, 1):
                paths.append(tmp / f"page-{i:03d}.png")
                scale = 1440 / max(page.rect.width, page.rect.height)
                page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(str(paths[-1]))
                texts.append(page.get_text())
                per_page = set()
                for data in page.get_fonts():
                    fonts.add(data[3])
                    per_page.add(data[3])
                    if data[1] == "n/a":
                        unembedded.add(data[3])
                rect = page.cropbox
                details.append(_page_detail(rect.width, rect.height,
                                            (word[:5] for word in page.get_text("words")), per_page))
        return texts, fonts, paths, "PyMuPDF " + str(fitz.VersionBind), unembedded
    if shutil.which("pdftoppm"):
        _run("pdftoppm", "-png", "-scale-to", "1440", pdf, tmp / "page", timeout=90)
        paths = sorted(tmp.glob("page-*.png"), key=lambda p: int(p.stem[5:]))
        texts, fonts, unembedded = [], set(), set()
        if shutil.which("pdftotext"):
            try:
                parts = _run("pdftotext", "-raw", "-enc", "UTF-8", pdf, "-").split("\f")
                texts = parts[:len(paths)]
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                texts = []
            from lxml import etree
            try:
                xml = _run("pdftotext", "-bbox", "-enc", "UTF-8", pdf, "-")
                tree = etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True))
                for node in tree.iter("{*}page"):
                    words = [(*(float(w.get(v)) for v in ("xMin", "yMin", "xMax", "yMax")), w.text or "")
                             for w in node.iter("{*}word")]
                    details.append(_page_detail(float(node.get("width")), float(node.get("height")), words))
            except (ValueError, TypeError, etree.XMLSyntaxError, RuntimeError, OSError, subprocess.TimeoutExpired):
                details.clear()
        if shutil.which("pdffonts"):
            try:
                fonts, unembedded = _poppler_fonts(pdf)
                for i, detail in enumerate(details, 1):
                    detail["pdf_fonts"] = sorted(_poppler_fonts(pdf, "-f", i, "-l", i)[0])
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                if not fonts:
                    unembedded = None
        else:
            unembedded = None
        return texts, fonts, paths, "Poppler", unembedded
    import pdfplumber
    import pypdfium2
    texts, fonts, paths, unembedded = [], set(), [], set()
    with pdfplumber.open(pdf) as doc, pypdfium2.PdfDocument(pdf) as images:
        for i, page in enumerate(doc.pages):
            if unembedded is not None:
                try:
                    unembedded.update(_unembedded_fonts(page.page_obj.resources))
                except (AttributeError, ValueError, TypeError, KeyError, RecursionError):
                    unembedded = None
            per_page = {ch["fontname"] for ch in page.chars if ch.get("fontname")}
            fonts.update(per_page)
            details.append(_page_detail(page.width, page.height,
                           ((w["x0"], w["top"], w["x1"], w["bottom"], w["text"])
                            for w in page.extract_words()), per_page))
            texts.append(page.extract_text() or "")
            paths.append(tmp / f"page-{i+1:03d}.png")
            p = images[i]
            p.render(scale=1440 / max(p.get_size())).to_pil().save(paths[-1])
            p.close()
    return texts, fonts, paths, "pdfplumber + pypdfium2", unembedded


def _page_order(expected, texts):
    """Report only mutually swapped pages, using unique phrases rather than page numbers."""
    if len(expected) != len(texts):
        return []
    owners = {}
    for i, page in enumerate(expected):
        for item in page:
            for text in item.splitlines():
                phrase = _compact(text)
                if len(phrase) >= 8:
                    owners.setdefault(phrase, set()).add(i)
    printed = list(map(_compact, texts))
    hits = [set() for _ in printed]
    for phrase, pages in owners.items():
        if len(pages) == 1:
            hits[next(iter(pages))].update(i for i, page in enumerate(printed) if phrase in page)
    return [(i+1, j+1) for i, pages in enumerate(hits) if len(pages)==1
            for j in pages if i < j and hits[j] == {i}]


def _compare_pdf(pdf, report, expected, preferred):
    from PIL import Image
    warn, error = report["warnings"].append, report["errors"].append
    folder = pdf.parent / "previews"
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=pdf.parent, prefix="raster-") as t:
        details = []
        texts, fonts, images, engine, unembedded = _read_pdf(pdf, Path(t), details)
        report.update(pdf_pages=len(images), pdf_reader=engine, pdf_fonts=sorted(fonts),
                      pdf_unembedded=sorted(unembedded) if unembedded is not None else None)
        if not images or len(images) != len(report["slides"]):
            error(f"PDF pages {len(images)}, PPTX slides {len(report['slides'])}")
        for first, second in _page_order(expected, texts):
            error(f"PDF page order mismatch: unique text from p{first} and p{second} exchanged")
        if unembedded:
            warn("Check PDF portability, unembedded fonts: " + ", ".join(sorted(unembedded)))
        if len(texts) != len(images):
            warn("Incomplete PDF text extraction")
        if not fonts:
            warn("No usable PDF font inventory")
        if len(details) != len(images):
            warn("PDF text edge check incomplete")
        fallback = {}
        for i, path in enumerate(images):
            page = f"p{i+1} "
            dest = folder / f"page-{i+1:03d}.png"
            with Image.open(path) as im:
                w, h = report["size_pt"]
                if abs(im.width * h / (im.height * w) - 1) > .01:
                    warn(page + "PDF aspect ratio differs from PPTX")
                lo, hi = im.convert("L").getextrema()
                if hi == lo and i < len(expected) and any(expected[i]):
                    error(page + "blank raster despite planned content")
                elif hi - lo < 10:
                    warn(page + "near-blank raster")
            path.replace(dest)
            if i >= len(report["slides"]):
                continue
            row = report["slides"][i]
            row["preview"] = "previews/" + dest.name
            row["preview_sha256"] = _digest(dest)
            if i < len(details):
                row.update(details[i])
                if row["pdf_edge_text"]:
                    warn(page + "PDF text within 1 pt of page edge: " + row["pdf_edge_text"][0]["text"])
            available = row.get("pdf_fonts") or fonts
            requested = row["font_names"] or ([preferred] if preferred else [])
            for font in requested:
                if available and not any(_family(font) in _family(n) for n in available):
                    fallback.setdefault(font, []).append(i+1)
            if i < len(texts):
                actual = _compact(texts[i])
                row["pdf_text_characters"] = len(actual)
                if "\ufffd" in actual or "\x00" in actual:
                    warn(page + "possible missing glyph or broken PDF character map")
                missing = []
                total = 0
                for item in expected[i]:
                    for line in item.splitlines():
                        needle = _compact(line)
                        total += bool(needle)
                        if needle and needle not in actual:
                            missing.append(line[:80])
                row["pdf_text_lines"] = total
                row["pdf_text_misses"] = missing
                if missing:
                    warn(page + f"{len(missing)} native lines not recovered intact from PDF, inspect: " + missing[0])
        for font, pages in fallback.items():
            warn(f"Possible fallback or font alias in PDF: {font} on pages {pages}")
        report["previews"] = len(images)


def review(plan, out: Path, render=True, *, root=None):
    """Read-only with respect to PPTX. External PDF reuse requires explicit render=False."""
    out = Path(out).resolve()
    src, pdf = out / "presentation.pptx", out / "presentation.pdf"
    report = {"warnings": [], "errors": [], "slides": [], "rendered": False,
              "renderer": None, "previews": 0, "visual_review": "see run_report.json for signoff"}
    try:
        expected = _read_deck(plan, src, report, Path(root) if root is not None else None)
        report["pptx_sha256"] = _digest(src)
    except Exception as exc:
        report["errors"].append(f"PPTX inspection failed: {type(exc).__name__}: {exc}")
        return report
    try:
        if render:
            if not _export(src, pdf, report):
                return report
        elif not pdf.is_file() or pdf.stat().st_mtime_ns < src.stat().st_mtime_ns:
            report["warnings"].append("Skipped render. No current PDF was inspected.")
            return report
        else:
            report["renderer"] = "external (verify application, exact source and version)"
        with pdf.open("rb") as fp:
            if b"%PDF-" not in fp.read(1024):
                raise ValueError("invalid PDF signature")
            fp.seek(max(0, pdf.stat().st_size - 4096))
            if b"%%EOF" not in fp.read():
                raise ValueError("truncated PDF")
        report["pdf_sha256"] = _digest(pdf)
        old = out / "render_report.json"
        if not render and old.is_file():
            try:
                previous = json.loads(old.read_text(encoding="utf-8-sig"))
                if isinstance(previous, dict) and previous.get("renderer") and all(
                        previous.get(k) == report[k] for k in ("pptx_sha256", "pdf_sha256")):
                    report["renderer"] = previous["renderer"]
            except (ValueError, OSError):
                report["warnings"].append("Previous renderer metadata unavailable")
    except Exception as exc:
        report["warnings"].append(f"Export unavailable: {type(exc).__name__}: {exc}")
        return report
    try:
        _compare_pdf(pdf, report, expected, plan.get("constraints", {}).get("font"))
        report["rendered"] = report["previews"] > 0
    except Exception as exc:
        report["warnings"].append(f"PDF preview/check incomplete: {type(exc).__name__}: {exc}")
    return report
