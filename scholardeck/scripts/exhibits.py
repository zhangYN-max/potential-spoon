"""Editable DrawingML exhibits. Units: pt at the API, EMU in the drawing."""
import io
import math
import re
import unicodedata
import zipfile

from lxml import etree as ET

OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/"
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "r": OFFICE,
    "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": PKG + "relationships",
    "ct": PKG + "content-types",
}


def _tag(tag):
    prefix, key = tag.split(":")
    return "{%s}%s" % (NS[prefix], key)


def _root(tag, *others):
    prefix = tag.split(":")[0]
    ns = {prefix if prefix in ("p", "c") else None: NS[prefix]}
    ns.update({p: NS[p] for p in others})
    return ET.Element(_tag(tag), nsmap=ns)


def _add(parent, tag, text=None, **attrs):
    node = ET.SubElement(parent, _tag(tag),
                         {(_tag(k) if ":" in k else k): str(v) for k, v in attrs.items()})
    if text is not None:
        node.text = str(text)
    return node


def _xml(node):
    return ET.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def _emu(x):
    return round(x * 12700)


def _issue(issues, level, code, detail):
    issues.append(dict(level=level, code=code, detail=detail))


def _frame(data, box, shape_id, name, style, kind):
    x, y, w, h = box
    if not all(math.isfinite(v) for v in box) or w <= 0 or h <= 0:
        raise ValueError("Expected finite exhibit box [x, y, width>0, height>0] in points")
    frame = _root("p:graphicFrame", "a", "c", "r")
    nv = _add(frame, "p:nvGraphicFramePr")
    _add(nv, "p:cNvPr", id=shape_id, name=name, descr=data.get("alt") or data.get("caption") or name)
    _add(_add(nv, "p:cNvGraphicFramePr"), "a:graphicFrameLocks", noGrp=1)
    props = _add(nv, "p:nvPr")
    if style.get("ph") is not None:
        _add(props, "p:ph", **style["ph"])
    xfrm = _add(frame, "p:xfrm")
    _add(xfrm, "a:off", x=_emu(x), y=_emu(y))
    _add(xfrm, "a:ext", cx=_emu(w), cy=_emu(h))
    uri = NS["c"] if kind == "chart" else NS["a"].rsplit("/", 1)[0] + "/table"
    return frame, _add(_add(frame, "a:graphic"), "a:graphicData", uri=uri)


def _color(node, key, opacity=None):
    color = _add(_add(node, "a:solidFill"), "a:schemeClr", val=key)
    if opacity is not None:
        _add(color, "a:alpha", val=opacity)


def _font(node, style, color="tx1"):
    _color(node, color)
    _add(node, "a:latin", typeface=style.get("font") or "+mn-lt")
    _add(node, "a:ea", typeface=style.get("east_asian_font") or "+mn-ea")


def _width(text):
    # Font-independent screening. The PDF inspection remains authoritative.
    return sum(0 if unicodedata.combining(c) else
               1.03 if unicodedata.east_asian_width(c) in ("W", "F") else
               .35 if c in " ilI.,:;!|'" else .91 if c in "MW@%" else .62 for c in text)


def _lines(text, width):
    n = 0
    for line in text.split("\n"):
        used = 0
        n += 1
        for token in re.findall(r"[a-zA-Z0-9_+%.−-]+|.", line):
            w = _width(token)
            if used and used + w > width:
                used = 0
                n += 1
            used += w
    return n


def _sizes(style):
    minimum = float(style.get("min_size", 12))
    requested = float(style.get("size", 16))
    if not 1 <= minimum <= 400 or not 1 <= requested <= 400:
        raise ValueError("Expected text sizes in points between 1 and 400")
    return max(minimum, requested), minimum


def _partition(sizes, total):
    """Use cumulative rounding so the last cell closes exactly on the frame."""
    acc, prev, out = 0, 0, []
    for size in sizes:
        acc += size
        out.append(_emu(acc) - prev)
        prev = _emu(acc)
    out[-1] += _emu(total) - prev
    if min(out) <= 0:
        raise ValueError("Exhibit too small for positive cell sizes")
    return out


def _fit_table(data, rows, width, height, style, issues):
    n = len(rows[0])
    ratios = data.get("widths")
    if ratios is not None and (len(ratios) != n or not all(math.isfinite(r) and r > 0 for r in ratios)):
        raise ValueError("table.widths needs one positive weight per column")
    # Give every column room for its longest unbreakable token, then distribute
    # remaining width to columns that would otherwise wrap the most.
    ideal, floors = [], []
    for col in zip(*rows):
        lines = "\n".join(col)
        ideal.append(max(1, *(1.05 * _width(s) for s in lines.split("\n"))))
        floors.append(max([1.1] + [_width(t) * 1.06 for t in re.findall(r"[a-zA-Z0-9_+%.−-]+", lines)]))
    requested, minimum = _sizes(style)
    size = requested
    while True:
        need = [x * size + 9 for x in floors]
        if ratios is not None:
            widths = [width * r / sum(ratios) for r in ratios]
        elif sum(need) >= width:
            widths = [width * r / sum(need) for r in need]
        else:
            weights = [max(1, i - f) ** .72 for i, f in zip(ideal, floors)]
            widths = [a + (width - sum(need)) * b / sum(weights) for a, b in zip(need, weights)]
        heights = [6 + size * 1.33 * max(_lines(t, max(.1, (w - 8) / size / 1.05))
                                          for t, w in zip(row, widths)) for row in rows]
        narrow = [i + 1 for i, (w, m) in enumerate(zip(widths, need)) if w + .01 < m]
        if size <= minimum or (not narrow and sum(heights) <= height):
            break
        size = max(minimum, size - .5)
    if size < requested:
        _issue(issues, "WARNING", "table_size_adjusted",
               f"Table text {requested:g} → {size:g} pt, minimum {minimum:g} pt")
    if narrow or sum(heights) > height:
        _issue(issues, "FAIL", "table_fit",
               f"Estimated {sum(heights):.1f} pt for {height:.1f} pt at {size:g} pt. "
               f"Columns at risk: {narrow}. Reflow or split the table, retain headers and units.")
    spare = (height - sum(heights)) / len(rows)
    if spare >= 0:
        heights = [h + spare for h in heights]
    else:
        heights = [height * h / sum(heights) for h in heights]
    return _partition(widths, width), _partition(heights, height), round(size * 100)


def create_table(data, box, shape_id, name, style):
    """Native table. First row is the header. Never silently drop a cell."""
    raw = data["rows"]
    if (not raw or not isinstance(raw[0], (tuple, list)) or not raw[0] or
            any(not isinstance(r, (tuple, list)) or len(r) != len(raw[0]) for r in raw)):
        raise ValueError("table.rows must be a nonempty rectangular array")
    if any(isinstance(v, float) and not math.isfinite(v) for r in raw for v in r):
        raise ValueError("Nonfinite table number. Use the source's explicit missing-value label.")
    rows = [["" if v is None else str(v).replace("\r\n", "\n").replace("\r", "\n") for v in r] for r in raw]
    issues = []
    if any(v is None for r in raw for v in r):
        _issue(issues, "WARNING", "table_null", "Null cells are blank. Explain the missing values in the caption.")
    frame, gd = _frame(data, box, shape_id, name, style, "table")
    widths, heights, size = _fit_table(data, rows, box[2], box[3], style, issues)
    table = _add(gd, "a:tbl")
    _add(table, "a:tblPr", firstRow=1, bandRow=0)
    grid = _add(table, "a:tblGrid")
    for width in widths:
        _add(grid, "a:gridCol", w=width)
    for i, (row, height) in enumerate(zip(rows, heights)):
        tr = _add(table, "a:tr", h=height)
        for j, value in enumerate(row):
            tc = _add(tr, "a:tc")
            body = _add(tc, "a:txBody")
            _add(body, "a:bodyPr", wrap="square")
            _add(body, "a:lstStyle")
            for line in value.split("\n"):
                p = _add(body, "a:p")
                _add(_add(p, "a:pPr", algn="l" if j == 0 else "ctr"), "a:buNone")
                r = _add(p, "a:r")
                _font(_add(r, "a:rPr", sz=size, b=int(i == 0)), style, "bg1" if i == 0 else "tx1")
                _add(r, "a:t", line)
                _add(p, "a:endParaRPr", sz=size)
            props = _add(tc, "a:tcPr", marL=_emu(4), marR=_emu(4), marT=_emu(2), marB=_emu(2), anchor="ctr")
            for side in ("L", "R", "T", "B"):
                ln = _add(props, "a:ln" + side, w=_emu(.6))
                if side == "B":
                    _color(ln, "accent1", 45000)
                else:
                    _add(ln, "a:noFill")
            _color(props, "tx1" if i == 0 else "bg1")
    return frame, issues


def _col(number):
    letters = ""
    while number:
        number, rem = divmod(number - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _rels(kind, dest):
    rels = _root("rel:Relationships")
    _add(rels, "rel:Relationship", Id="rId1", Type=OFFICE + "/" + kind, Target=dest)
    return _xml(rels)


def _workbook(categories, series):
    """Pack an internal workbook, keeping all labels literal even when they begin with '='."""
    types = _root("ct:Types")
    _add(types, "ct:Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    _add(types, "ct:Default", Extension="xml", ContentType="application/xml")
    for path, subtype in (("workbook.xml", "sheet.main"), ("worksheets/sheet1.xml", "worksheet")):
        _add(types, "ct:Override", PartName="/xl/" + path,
             ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml." + subtype + "+xml")
    book = _root("x:workbook", "r")
    _add(_add(book, "x:sheets"), "x:sheet", name="Data", sheetId=1, **{"r:id": "rId1"})
    sheet = _root("x:worksheet")
    _add(sheet, "x:dimension", ref=f"A1:{_col(len(series)+1)}{len(categories)+1}")
    rows = _add(sheet, "x:sheetData")
    labels = [""] + [s["name"] for s in series]
    for i in range(len(categories) + 1):
        row = _add(rows, "x:row", r=i + 1)
        values = labels if i == 0 else [categories[i-1]] + [s["values"][i-1] for s in series]
        for j, value in enumerate(values):
            if value is None:
                continue
            ref = f"{_col(j+1)}{i+1}"
            if i == 0 or j == 0:
                cell = _add(row, "x:c", r=ref, t="inlineStr")
                # Excel interprets the literal pattern _xNNNN_ as an escape.
                val = re.sub(r"_(?=x[0-9a-fA-F]{4}_)", "_x005F_", value)
                t = _add(_add(cell, "x:is"), "x:t", val)
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            else:
                _add(_add(row, "x:c", r=ref, t="n"), "x:v", value)
    buf = io.BytesIO()
    files = {"[Content_Types].xml": _xml(types),
             "_rels/.rels": _rels("officeDocument", "xl/workbook.xml"),
             "xl/workbook.xml": _xml(book),
             "xl/_rels/workbook.xml.rels": _rels("worksheet", "worksheets/sheet1.xml"),
             "xl/worksheets/sheet1.xml": _xml(sheet)}
    with zipfile.ZipFile(buf, "w") as z:
        for path, content in files.items():
            z.writestr(zipfile.ZipInfo(path), content, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _cache(parent, formula, vals, numeric=False):
    tag = "c:num" if numeric else "c:str"
    ref = _add(parent, tag + "Ref")
    _add(ref, "c:f", "Data!" + formula)
    cache = _add(ref, tag + "Cache")
    if numeric:
        _add(cache, "c:formatCode", "General")
    _add(cache, "c:ptCount", val=len(vals))
    for j, v in enumerate(vals):
        if v is not None:
            _add(_add(cache, "c:pt", idx=j), "c:v", v)


def _chart_input(data, issues):
    cats, series = data["categories"], data["series"]
    if (not isinstance(cats, list) or not isinstance(series, list) or
            not 1 <= len(cats) < 1048576 or not 1 <= len(series) <= 255):
        raise ValueError("Need 1..1048575 categories and 1..255 series")
    if any(c is None or not str(c).strip() for c in cats):
        raise ValueError("Missing category label")
    cats = [str(c) for c in cats]
    if len(set(cats)) != len(cats):
        _issue(issues, "WARNING", "repeated_category", "Repeated category labels. Verify grouping.")
    names = set()
    for s in series:
        if not isinstance(s.get("name"), str) or not s["name"].strip() or s["name"] in names:
            raise ValueError("Each series needs a distinct nonempty string name")
        names.add(s["name"])
        vals = s["values"]
        if not isinstance(vals, list) or len(vals) != len(cats):
            raise ValueError(f"Series {s['name']} must contain one number or null per category")
        present = [v for v in vals if v is not None]
        if not present or any(type(v) not in (int, float) or not math.isfinite(v) for v in present):
            raise ValueError(f"Series {s['name']} requires finite JSON numbers and at least one observation")
        if None in vals:
            _issue(issues, "WARNING", "chart_gap", f"Missing observations in {s['name']} kept as gaps, never set to zero")
        if any(float(f"{v:.15g}") != v for v in present):
            _issue(issues, "WARNING", "excel_precision", f"Excel may round {s['name']} beyond 15 significant digits")
    return cats, series


def _chart_text(node, size, style, title=None, vertical=False):
    body = _add(node, "c:txPr") if title is None else _add(_add(node, "c:tx"), "c:rich")
    _add(body, "a:bodyPr", rot=-5400000 if vertical else 0)
    _add(body, "a:lstStyle")
    p = _add(body, "a:p")
    _font(_add(_add(p, "a:pPr"), "a:defRPr", sz=round(100 * size)), style)
    if title is not None:
        _add(_add(p, "a:r"), "a:t", title)
    _add(p, "a:endParaRPr", sz=round(100 * size))


def _axes(plot, data, size, style, horizontal, axis_ids):
    flat = [v for s in data["series"] for v in s["values"] if v is not None]
    for cat in (True, False):
        axis = _add(plot, "c:catAx" if cat else "c:valAx")
        _add(axis, "c:axId", val=axis_ids[0 if cat else 1])
        scale = _add(axis, "c:scaling")
        # In horizontal bars reverse categories so the first source row is at the top.
        _add(scale, "c:orientation", val="maxMin" if horizontal and cat else "minMax")
        if not cat and data.get("kind") != "line":
            if min(flat) >= 0:
                _add(scale, "c:min", val=0)
            elif max(flat) <= 0:
                _add(scale, "c:max", val=0)
        _add(axis, "c:delete", val=0)
        vertical = cat == horizontal
        _add(axis, "c:axPos", val="l" if vertical else "b")
        if not cat:
            grid = _add(axis, "c:majorGridlines")
            _color(_add(_add(grid, "c:spPr"), "a:ln", w=_emu(.6)), "tx1", 18000)
        label = data.get("category_unit" if cat else "unit")
        if label:
            title = _add(axis, "c:title")
            _chart_text(title, size, style, title=label, vertical=vertical)
            _add(title, "c:overlay", val=0)
        if not cat:
            _add(axis, "c:numFmt", formatCode="General", sourceLinked=0)
        _add(axis, "c:majorTickMark", val="none")
        _add(axis, "c:minorTickMark", val="none")
        _add(axis, "c:tickLblPos", val="low")
        _chart_text(axis, size, style)
        _add(axis, "c:crossAx", val=axis_ids[1 if cat else 0])
        _add(axis, "c:crosses", val="max" if horizontal and not cat else "autoZero")
        if cat:
            _add(axis, "c:auto", val=0)
            _add(axis, "c:lblAlgn", val="ctr")
            _add(axis, "c:lblOffset", val=100)
            _add(axis, "c:tickLblSkip", val=1)
        else:
            _add(axis, "c:crossBetween", val="between")


def create_chart(data, box, shape_id, name, style, rid, index):
    """Return frame, package parts, MIME overrides and diagnostics. Caller owns the slide relation."""
    issues = []
    kind = data.get("kind", "column")
    if kind not in ("column", "bar", "line"):
        raise ValueError("chart.kind must be column, bar or line")
    cats, series = _chart_input(data, issues)
    frame, gd = _frame(data, box, shape_id, name, style, "chart")
    _add(gd, "c:chart", **{"r:id": rid})
    size, _ = _sizes(style)
    w, h = box[2:]
    horizontal, line = kind == "bar", kind == "line"
    if (len(series) > 6 or (horizontal and h - 4*size < len(cats) * size * 1.5) or
            (not horizontal and w - 5*size < sum((_width(c) + .65)*size for c in cats)) or
            (horizontal and max(map(_width, cats))*size > .45*w) or
            sum((_width(s["name"]) + 3)*size for s in series) > 1.8*w or h < 8*size):
        _issue(issues, "WARNING", "chart_density",
               "Review label/legend fit and distinguishability in the PDF. Prefer horizontal bars for long categories.")
    root = _root("c:chartSpace", "a", "r")
    chart = _add(root, "c:chart")
    _add(chart, "c:autoTitleDeleted", val=1)
    plot = _add(chart, "c:plotArea")
    _add(plot, "c:layout")
    group = _add(plot, "c:lineChart" if line else "c:barChart")
    if not line:
        _add(group, "c:barDir", val="bar" if horizontal else "col")
    _add(group, "c:grouping", val="standard" if line else "clustered")
    _add(group, "c:varyColors", val=0)
    for i, s in enumerate(series):
        col = _col(i + 2)
        stroke = "accent" + str(i % 6 + 1)
        ser = _add(group, "c:ser")
        _add(ser, "c:idx", val=i)
        _add(ser, "c:order", val=i)
        _cache(_add(ser, "c:tx"), f"${col}$1", [s["name"]])
        sp = _add(ser, "c:spPr")
        if line:
            _color(_add(sp, "a:ln", w=_emu(2.5)), stroke)
            marker = _add(ser, "c:marker")
            _add(marker, "c:symbol", val=("circle", "square", "triangle", "diamond", "plus", "x")[i % 6])
            _add(marker, "c:size", val=6)
            _color(_add(marker, "c:spPr"), stroke)
        else:
            _color(sp, stroke)
            _add(_add(sp, "a:ln"), "a:noFill")
        _cache(_add(ser, "c:cat"), f"$A$2:$A${len(cats)+1}", cats)
        _cache(_add(ser, "c:val"), f"${col}$2:${col}${len(cats)+1}", s["values"], numeric=True)
        if line:
            _add(ser, "c:smooth", val=0)
    if line:
        _add(group, "c:marker", val=1)
        _add(group, "c:smooth", val=0)
    else:
        _add(group, "c:gapWidth", val=60)
        _add(group, "c:overlap", val=0)
    axis_ids = (101, 102)
    for axis_id in axis_ids:
        _add(group, "c:axId", val=axis_id)
    _axes(plot, data, size, style, horizontal, axis_ids)
    legend = _add(chart, "c:legend")
    _add(legend, "c:legendPos", val="b")
    _add(legend, "c:overlay", val=0)
    _chart_text(legend, size, style)
    _add(chart, "c:plotVisOnly", val=1)
    _add(chart, "c:dispBlanksAs", val="gap")
    _color(_add(root, "c:spPr"), "bg1")
    _add(_add(root, "c:externalData", **{"r:id": "rId1"}), "c:autoUpdate", val=0)
    chart_path = f"ppt/charts/chart{index}.xml"
    book_name = f"ScholarChart{index}.xlsx"
    book_path = "ppt/embeddings/" + book_name
    parts = {chart_path: _xml(root),
             f"ppt/charts/_rels/chart{index}.xml.rels": _rels("package", "../embeddings/" + book_name),
             book_path: _workbook(cats, series)}
    types = {chart_path: "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
             book_path: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    return frame, parts, types, issues


def verify_table(frame, data):
    """Read a generated frame back, preserving row, cell, and paragraph boundaries."""
    issues = []
    rows = []
    for tr in frame.findall(".//a:tbl/a:tr", NS):
        rows.append(["\n".join("".join(p.itertext(_tag("a:t"))) for p in cell.findall("a:txBody/a:p", NS))
                     for cell in tr.findall("a:tc", NS)])
    expected = [["" if v is None else str(v).replace("\r\n", "\n").replace("\r", "\n")
                 for v in row] for row in data["rows"]]
    if rows != expected:
        _issue(issues, "FAIL", "table_content", "Saved native table cells differ from the planned row order or text.")
    return issues


def verify_chart(chart_bytes, workbook_bytes, data):
    """Three-way check for this writer's chart cache, linked cells and source plan."""
    issues = []
    parser = ET.XMLParser(resolve_entities=False, no_network=True)
    try:
        chart = ET.fromstring(chart_bytes, parser)
        with zipfile.ZipFile(io.BytesIO(workbook_bytes)) as z:
            sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"), parser)
        cells = {}
        for cell in sheet.findall(".//x:c", NS):
            address = cell.get("r")
            if cell.find("x:f", NS) is not None or address in cells:
                raise ValueError(f"Formula or duplicate cell at {address}")
            if cell.get("t") == "inlineStr":
                text = cell.findtext("x:is/x:t", "", NS)
                cells[address] = re.sub(r"_x005F_(?=x[0-9a-fA-F]{4}_)", "_", text)
            else:
                cells[address] = float(cell.findtext("x:v", "", NS))
        cats = [str(v) for v in data["categories"]]
        expected = data["series"]
        saved = chart.findall(".//c:ser", NS)
        if len(saved) != len(expected):
            raise ValueError("Series count differs from plan")
        if chart.findtext(".//c:valAx/c:title//a:t", "", NS) != str(data.get("unit") or ""):
            raise ValueError("Value axis unit differs from plan")
        for i, (ser, source) in enumerate(zip(saved, expected)):
            col = _col(i + 2)
            for key, vals, column, start in (("tx", [source["name"]], col, 1),
                                             ("cat", cats, "A", 2),
                                             ("val", source["values"], col, 2)):
                numeric = key == "val"
                typ = "num" if numeric else "str"
                ref = ser.find(f"c:{key}/c:{typ}Ref", NS)
                formula = f"Data!${column}${start}"
                if key != "tx":
                    formula += f":${column}${start + len(vals) - 1}"
                if ref is None or ref.findtext("c:f", "", NS) != formula:
                    raise ValueError(f"Invalid data binding, expected {formula}")
                cache = ref.find(f"c:{typ}Cache", NS)
                if cache is None or cache.xpath("c:ptCount/@val", namespaces=NS) != [str(len(vals))]:
                    raise ValueError(f"Cache length mismatch for {formula}")
                observed = {}
                for pt in cache.findall("c:pt", NS):
                    j = int(pt.get("idx"))
                    if j in observed or not 0 <= j < len(vals):
                        raise ValueError(f"Unexpected cache index {j} for {formula}")
                    val = pt.findtext("c:v", "", NS)
                    observed[j] = float(val) if numeric else val
                for j, val in enumerate(vals):
                    cell = f"{column}{j + start}"
                    if numeric and val is not None:
                        val = float(val)
                    if observed.get(j) != val or cells.get(cell) != val:
                        raise ValueError(f"Series {i + 1} {key} mismatch at Data!{cell}")
    except (ET.XMLSyntaxError, KeyError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        _issue(issues, "FAIL", "chart_content", str(exc))
    return issues
