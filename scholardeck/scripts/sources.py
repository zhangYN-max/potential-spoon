"""Read original materials and check slide-level claims against local evidence.

Nothing here runs a model or fetches remote data. Pages are 1-based in the public
interface. `check` proves text matches and elementary arithmetic, not entailment.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, DecimalException, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import posixpath
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def _run(args, timeout=45):
    p = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout, check=False)
    if p.returncode:
        raise RuntimeError(f"{args[0]}: " + p.stderr.decode("utf8", "replace")[:360])
    return p.stdout.decode("utf8", "replace")


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    return fitz


def _pdf_text(path):
    errors = []
    if shutil.which("pdftotext"):
        try:
            data = _run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"], 85)
            pages = data.split("\f")
            if not pages[-1].strip() and len(pages) > 1:
                pages.pop()
            return pages, "pdftotext -layout"
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            errors.append(str(error))
    try:
        with _fitz().open(path) as doc:
            return [p.get_text(sort=True) for p in doc], "PyMuPDF"
    except (ImportError, AttributeError, RuntimeError, ValueError) as error:
        errors.append(str(error))
    try:
        from pypdf import PdfReader
        return [p.extract_text() or "" for p in PdfReader(path).pages], "pypdf"
    except ImportError as error:
        errors.append(str(error))
    raise RuntimeError("PDF text unavailable: " + " | ".join(errors))


def crop_pdf(path, page, box, dest):
    """Rasterize the complete visible page, crop within its actual dimensions."""
    source, dest = Path(path).resolve(), Path(dest)
    if type(page) is not int or page < 1:
        raise ValueError("PDF page must be an integer starting at 1")
    x0, y0, x1, y1 = [float(n) for n in box]
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("Expected [left,top,right,bottom] fractions in 0..1")
    if source == dest.resolve() or dest.suffix.lower() != ".png":
        raise ValueError("Choose a new PNG destination for the crop")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        prefix = Path(scratch).resolve() / "page"
        image = prefix.with_suffix(".png")
        # Increase source resolution for small panels without unbounded memory.
        side = min(4400, max(2200, round(1500 / max(x1-x0, y1-y0))))
        args = ["pdftoppm", "-f", page, "-l", page, "-singlefile", "-cropbox",
                "-scale-to", side, "-png"]
        use_poppler = bool(shutil.which("pdftoppm"))
        if use_poppler:
            try:
                _run([*args, source, prefix])
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                use_poppler = False
        if not use_poppler:
            fitz = _fitz()
            with fitz.open(source) as doc:
                p = doc[page - 1]
                scale = side / max(p.rect.width, p.rect.height)
                p.get_pixmap(matrix=fitz.Matrix(scale, scale)).save(str(image))
        with image.open("rb") as f:
            w, h = struct.unpack(">II", f.read(24)[16:])
        l, t, r, b = round(x0*w), round(y0*h), round(x1*w), round(y1*h)
        if min(r-l, b-t) < 1:
            raise ValueError("Crop region is smaller than a pixel")
        if (l, t, r, b) == (0, 0, w, h):
            image.replace(dest)
        else:
            try:
                from PIL import Image
                with Image.open(image) as im:
                    im.crop((l, t, r, b)).save(dest)
            except ImportError:
                if use_poppler:
                    _run([*args, "-x", l, "-y", t, "-W", r-l, "-H", b-t,
                          source, prefix])
                    image.replace(dest)
                else:
                    pix = fitz.Pixmap(str(image))
                    out = fitz.Pixmap(pix.colorspace, fitz.IRect(l, t, r, b), pix.alpha)
                    out.copy(pix, out.irect)
                    out.set_origin(0, 0)
                    out.save(str(dest))
    return dest


def _read_pdf(path, dest):
    pages, tool = _pdf_text(path)
    tag = path.stem + "-" + hashlib.sha256(str(path).encode()).hexdigest()[:8]
    log = {"source": path.name, "parser": tool, "pages": len(pages), "review": []}
    weak = [i for i, text in enumerate(pages) if len(re.findall(r"\w", text)) < 12]
    langs = ""
    if weak and shutil.which("tesseract"):
        try:
            available = _run(["tesseract", "--list-langs"], 6).splitlines()
            langs = "+".join(lang for lang in ("chi_sim", "eng") if lang in available)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
    stop = time.monotonic() + 60
    for index, i in enumerate(weak):
        item = {"page": i + 1, "status": "sparse text, inspect original"}
        log["review"].append(item)
        if not langs or index >= 8 or time.monotonic() >= stop:
            continue
        png = dest / f"{tag}-ocr-{i+1}.png"
        try:
            crop_pdf(path, i + 1, [0, 0, 1, 1], png)
            text = _run(["tesseract", png, "stdout", "-l", langs], 15).strip()
            if text:
                pages[i] += "\n[OCR: verify visually]\n" + text
                item.update(status="OCR candidate only", languages=langs, preview=png.name)
        except (RuntimeError, ValueError, ImportError, OSError, subprocess.TimeoutExpired) as error:
            item["error"] = str(error)[:360]
    (dest / f"{tag}.extraction.json").write_text(
        json.dumps(log, ensure_ascii=False, indent=2), encoding="utf8")
    return pages


def _local(name):
    return name.rsplit("}", 1)[-1]


def _read_xml(archive, part):
    if archive.getinfo(part).file_size > 96 * 1024 * 1024:
        raise ValueError(f"Oversized XML part: {part}")
    return ET.fromstring(archive.read(part))


def _relationships(archive, part):
    base, name = posixpath.split(part)
    location = posixpath.join(base, "_rels", name + ".rels")
    if location not in archive.namelist():
        return {}
    return {r.get("Id"): posixpath.normpath(posixpath.join(base, r.get("Target"))).lstrip("/")
            for r in _read_xml(archive, location) if r.get("TargetMode") != "External"}


def _rid(element):
    return next(v for k, v in element.attrib.items() if k.endswith("}id"))


def _lines(root, notes=False):
    """Read XML in document order. Preserve line-level cell relationships."""
    kind = _local(root.tag)
    if kind in {"del", "moveFrom"}:
        return
    if notes and kind == "sp":
        ph = root.find(".//{*}ph")
        if ph is not None and ph.get("type") != "body":
            return
    if kind == "tr":
        yield "\t".join(" ".join(_lines(cell)) for cell in root if _local(cell.tag) == "tc")
    elif kind == "p":
        text = "".join((node.text or "") if _local(node.tag) == "t"
                       else {"br": "\n", "tab": "\t"}.get(_local(node.tag), "")
                       for node in root.iter())
        if text.strip():
            yield text
    else:
        for child in root:
            yield from _lines(child, notes)


def _slides(archive):
    part = "ppt/presentation.xml"
    rel = _relationships(archive, part)
    for item in _read_xml(archive, part).findall("./{*}sldIdLst/{*}sldId"):
        slide = rel[_rid(item)]
        lines = list(_lines(_read_xml(archive, slide)))
        for target in _relationships(archive, slide).values():
            if target.startswith("ppt/notesSlides/"):
                text = list(_lines(_read_xml(archive, target), notes=True))
                if text:
                    lines.extend(["[Speaker notes]", *text])
        yield "\n".join(lines)


def _sheets(archive):
    part = "xl/workbook.xml"
    rel = _relationships(archive, part)
    strings = []
    if "xl/sharedStrings.xml" in archive.namelist():
        strings = ["".join(node.text or "" for node in si.iterfind(".//{*}t"))
                   for si in _read_xml(archive, "xl/sharedStrings.xml")]
    for sheet in _read_xml(archive, part).findall("./{*}sheets/{*}sheet"):
        data = _read_xml(archive, rel[_rid(sheet)])
        lines = [f"[{sheet.get('name')}]  raw cells"]
        for row in data.findall("./{*}sheetData/{*}row"):
            fields = []
            for cell in row.findall("./{*}c"):
                value = cell.findtext("./{*}v") or ""
                if cell.get("t") == "s" and value:
                    value = strings[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = "".join(s.text or "" for s in cell.iterfind(".//{*}t"))
                elif cell.find("./{*}f") is not None:
                    value = "[cached] " + value if value else "[formula without cache]"
                fields.append(f"{cell.get('r')}={value}")
            lines.append("\t".join(fields))
        yield "\n".join(lines)


def extract(path, dest):
    """Return physical PDF pages/slides, one page per sheet, or one logical text."""
    path, dest = Path(path).resolve(), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _read_pdf(path, dest)
    if ext in {".docx", ".pptx", ".potx", ".xlsx"}:
        with ZipFile(path) as archive:
            if ext == ".docx":
                return ["\n".join(_lines(_read_xml(archive, "word/document.xml")))]
            return list(_sheets(archive) if ext == ".xlsx" else _slides(archive))
    if ext not in {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".tex",
                   ".rst", ".bib", ".yaml", ".yml", ".xml", ".html", ".htm"}:
        raise ValueError(f"Unsupported source: {ext}")
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            text = data.decode("gb18030")
    if ext == ".json":
        text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    return [text.replace("\r\n", "\n").replace("\r", "\n")]


# Keep signs, decimal points, exponents and units. Ignore labels such as Fig. 2b
# in quantity checks and check them separately against the cited document.
_LABEL = re.compile(
    r"(?<![a-z])(fig(?:ure)?\.?|图|tab(?:le)?\.?|表)\s*"
    r"([sS]?\d+(?:\.\d+)*)(?:\s*\(([a-z])\)|([a-z])(?![a-z]))?", re.I)
_UNITS = (
    r"percentage\s+points?|个百分点|pp\b|p\.p\.|%|‰|percent\b|"
    r"°\s*[CF]|[kmcμunpfMGT]?(?:mol|Hz|Pa|J|W|V|m[23]?|g|s|L|l|A|K|N|B|bit|bp)"
    r"(?:/[kmcμunpfMGT]?(?:mol|s|h|m[23]?|g|L|l))?(?![a-zA-Z])|"
    r"min\b|h\b|倍|年|天|周|小时|秒|毫秒|厘米|毫米|千克|克|万元|元|人|例")
_NUM = re.compile(
    r"(?<![a-zA-Z0-9])([+\-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    r"(?:[Ee][+\-]?\d+)?)(?: *(" + _UNITS + r"))?")


def _norm(text):
    return unicodedata.normalize("NFKC", str(text)).replace("−", "-").replace("\xad", "")


def _labels(text):
    return {("fig" if kind[0].lower() in ("f", "图") else "table",
             num.lower(), (a or b or "").lower()) for kind, num, a, b in _LABEL.findall(_norm(text))}


def _compatible(label, candidates):
    same = {c[2] for c in candidates if label[:2] == c[:2]}
    # Explicit panel labels outrank a generic citation to the same figure.
    return bool(same) and (not label[2] or same == {""} or label[2] in same)


def _quantities(text):
    clean = _LABEL.sub(" ", _norm(text))
    for m in _NUM.finditer(clean):
        value, unit = m.groups()
        unit = re.sub(r"\s+", "", unit or "")
        if unit in {"percentagepoint", "percentagepoints", "个百分点", "p.p."}:
            unit = "pp"
        if unit == "percent":
            unit = "%"
        yield Decimal(value.replace(",", "")), unit


def _qty_str(qty):
    value, unit = qty
    return str(value) + unit


def _percent_header(header):
    return bool(re.search(r"(?:^%$|\(\s*%\s*\)|\[\s*%\s*\])", _norm(header).strip()))


def _with_unit(cell, header):
    raw = _norm(cell).strip()
    if _percent_header(header) and re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", raw):
        return raw + "%"
    return str(cell)


def _percent_context(quote):
    """Recognize explicit percentage columns in a single quoted table block."""
    lines = _norm(quote).splitlines()
    if len(lines) < 2:
        return
    header = lines[0]
    sep = next((s for s in ("\t", ",", "|") if s in header), None)

    def fields(line):
        if sep:
            return [item.strip() for item in line.strip("|").split(sep)]
        return re.sub(r"\s+(?=\(%\)|\[%\])", "", line.strip()).split()

    labels = fields(header)
    if len(labels) < 2 or not any(_percent_header(c) for c in labels[1:]):
        return
    rows = [fields(line) for line in lines[1:] if line.strip()]
    if any(len(row) != len(labels) for row in rows):
        return
    for row in rows:
        for h, value in zip(labels[1:], row[1:]):
            annotated = _with_unit(value, h)
            if annotated != value:
                yield _single(annotated)


def _flat(text):
    # Keep one separator between alphanumerics: "1 23" must not become "123".
    return re.sub(r"(?<![0-9A-Za-z])\s+|\s+(?![0-9A-Za-z])", "",
                  " ".join(_norm(text).split()))


def _match(page, quote):
    """Match a literal excerpt, returning original logical line numbers."""
    lines = [_flat(line) for line in page.splitlines()]
    text, line_at = [], []
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        if text and re.match(r"[a-zA-Z0-9]", text[-1][-1]) and re.match(r"[a-zA-Z0-9]", line):
            text.append(" ")
            line_at.append(n)
        text.append(line)
        line_at.extend([n] * len(line))
    target = _flat(quote)
    if not target:
        return None
    before = r"(?<![\d.\-+])" if re.match(r"[0-9]", target) else ""
    after = r"(?!\d|\.\d|[%‰])" if target[-1].isdigit() else ""
    pattern = before + re.escape(target) + after
    found = re.search(pattern, "".join(text))
    if found is None:
        return None
    return [line_at[found.start()], line_at[found.end()-1]]


def _evidence_record(e, corpus):
    rec = {k: e.get(k) for k in ("id", "source", "page", "locator", "quote", "uncertainty")}
    rec["status"] = "UNVERIFIED"
    problems = []
    src = str(e.get("source") or "").replace("\\", "/")
    keys = [k for k in corpus if str(k).replace("\\", "/") == src]
    if not keys and src and "/" not in src:
        keys = [k for k in corpus if str(k).replace("\\", "/").split("/")[-1] == src]
    if len(keys) != 1:
        return rec, [("FAIL", "SOURCE_NOT_UNIQUE", f"{src} matched {len(keys)} sources")]
    pages, n = corpus[keys[0]], e.get("page")
    rec["source"] = str(keys[0])
    if type(n) is not int or not 1 <= n <= len(pages):
        return rec, [("FAIL", "SOURCE_PAGE", f"{src} page {n} outside 1..{len(pages)}")]
    text = pages[n-1]
    locator, quote = (str(e.get(k) or "").strip() for k in ("locator", "quote"))
    if not locator:
        problems.append(("FAIL", "MISSING_LOCATOR", "Give a section, row, panel or paragraph"))
    for label in sorted(_labels(locator)):
        if not _compatible(label, _labels(text)):
            problems.append(("UNVERIFIED", "LOCATOR_NOT_SEEN", f"{label} not found on cited page"))
    lines = _match(text, quote)
    if not lines:
        level = "UNVERIFIED" if len(text.strip()) < 12 or "[OCR: verify visually]" in text else "FAIL"
        problems.append((level, "QUOTE_MISMATCH", f"Check {src} p.{n} against the original"))
    else:
        rec["lines"] = lines
        rec["status"] = "TEXT_MATCH"
        inferred = sorted(_qty_str(v) for v in _percent_context(quote))
        if inferred:
            rec["percent_column_values"] = inferred
        if re.fullmatch(r"[-+]?[\d,.]+[%‰]?", _norm(quote)):
            problems.append(("UNVERIFIED", "WEAK_QUOTE", "Include the row label or surrounding clause"))
        if "[OCR: verify visually]" in text:
            rec["status"] = "OCR_MATCH"
            problems.append(("UNVERIFIED", "OCR_REVIEW", f"Read the original image of {src} p.{n}"))
        if "[cached]" in quote or "[formula without cache]" in quote:
            problems.append(("UNVERIFIED", "FORMULA_CACHE", "Recompute spreadsheet formula"))
    return rec, problems


def _single(value):
    found = list(_quantities(value))
    if len(found) != 1:
        raise ValueError(f"Expected one quantity in {value!r}")
    return found[0]


def _calculate(calc, quotes):
    operands = calc["operands"]
    if len(operands) != 2:
        raise ValueError("Expected [new, baseline]")
    (new, unit), (old, other) = [_single(x["value"]) for x in operands]
    if unit != other:
        raise ValueError("Mismatched operand units")
    for x in operands:
        if _single(x["value"]) not in _quantities(quotes[x["ref"]]):
            raise ValueError(f"Operand not in {x['ref']}")
    op = calc["op"]
    if op == "difference" and unit != "%":
        result = new - old
    elif op == "pp" and unit == "%":
        result, unit = new - old, "pp"
    elif op == "ratio" and old:
        result, unit = new / old, ""
    elif op == "relative_pct" and old > 0:
        result, unit = (new - old) / old * 100, "%"
    else:
        raise ValueError(f"Unsupported operation, units or baseline for {op}")
    digits = calc.get("digits", 2)
    if type(digits) is not int or not 0 <= digits <= 12:
        raise ValueError("digits outside 0..12")
    rounded = result.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    if (rounded, unit) != _single(calc["value"]):
        raise ValueError(f"Expected {rounded}{unit}")
    return (rounded, unit), {x["ref"] for x in operands}


def _ids(value):
    if isinstance(value, str):
        return [value] if value else []
    return list(dict.fromkeys(value or []))


def _parts(slide):
    """Yield key, content, default evidence and optional row/category anchor."""
    default = _ids(slide.get("refs"))
    for key in ("title", "claim", "notes", "transition", "uncertainty"):
        if slide.get(key):
            yield key, slide[key], default, ""
    for i, sentence in enumerate(slide.get("body") or []):
        yield f"body.{i}", sentence, default, ""
    for i, fig in enumerate(slide.get("figures") or []):
        yield f"figures.{i}", fig.get("caption") or "", _ids(fig.get("ref")), ""
    if slide.get("table"):
        table = slide["table"]
        ref = _ids(table.get("ref"))
        yield "table", table.get("caption") or "", ref, ""
        for i, row in enumerate(table["rows"]):
            cells = [_with_unit(value, header) for value, header in zip(row, table["rows"][0])]
            yield f"table.{i}", "\t".join(cells), ref, str(row[0]) if row and i else ""
    if slide.get("chart"):
        chart = slide["chart"]
        ref = _ids(chart.get("ref"))
        yield "chart", chart.get("caption") or "", ref, ""
        categories = chart["categories"]
        for i, series in enumerate(chart["series"]):
            yield f"chart.{i}", series["name"], ref, ""
            unit = "%" if chart.get("unit") == "%" else series["name"]
            for j, value in enumerate(series["values"]):
                category = str(categories[j]) if j < len(categories) else ""
                yield f"chart.{i}.{j}", f"{category}\t{_with_unit(value, unit)}", ref, category


def _row_problem(anchor, text, quotes):
    """If row labels are preserved, test numeric membership and column order."""
    if not anchor or "\t" not in text:
        return None
    expected = list(_quantities(text.split("\t", 1)[1]))
    if not expected:
        return None
    candidates = []
    for quote in quotes:
        for line in quote.splitlines():
            match = re.search(r"(?<![a-zA-Z0-9])" + re.escape(_norm(anchor).strip()) +
                              r"(?![a-zA-Z0-9])", _norm(line))
            if match:
                candidates.append(list(_quantities(_norm(line)[match.end():])))
    if not candidates:
        return "ROW_UNLOCATED"
    for row in candidates:
        if all(any(x[0] == y[0] and (x[1] == y[1] or not x[1] or not y[1]) for y in row)
               for x in expected):
            if len(expected) == len(row) and [x[0] for x in expected] != [x[0] for x in row]:
                return "ROW_ORDER"
            return None
    return "ROW_VALUE"


def _valid_exhibits(slide, issue):
    """Continue checking unrelated content after a malformed exhibit."""
    slide = dict(slide)
    chart = slide.get("chart")
    if chart is not None:
        if not (isinstance(chart, dict) and isinstance(chart.get("categories"), list)
                and chart["categories"] and isinstance(chart.get("series"), list)
                and chart["series"] and all(
                    isinstance(s, dict) and s.get("name") and isinstance(s.get("values"), list)
                    for s in chart["series"])):
            issue("INVALID_CHART", "Expected chart.categories and named series with values")
            slide.pop("chart")
        elif any(len(s["values"]) != len(chart["categories"]) for s in chart["series"]):
            issue("SERIES_LENGTH", "Categories and data points differ in count")
    table = slide.get("table")
    if table is not None:
        rows = table.get("rows") if isinstance(table, dict) else None
        if not (isinstance(rows, list) and rows and all(
                isinstance(row, list) and row and len(row) == len(rows[0]) for row in rows)):
            issue("INVALID_TABLE", "Expected equally sized, nonempty rows")
            slide.pop("table")
    figs = slide.get("figures")
    if figs is not None and not (isinstance(figs, list) and all(isinstance(f, dict) for f in figs)):
        issue("INVALID_FIGURES", "Expected a list of objects")
        slide.pop("figures")
    return slide


def _check(plan, corpus):
    """Validate slide citations, quoted content, quantities, captions and rows."""
    pages, issues, records, errors = [], [], {}, {}
    counts = defaultdict(int, {"quantities": 0, "unverified_quantities": 0,
                               "bound_parts": 0, "total_parts": 0, "calculations": 0})
    seen = set()
    for e in plan.get("evidence", []):
        eid = e.get("id")
        if not eid or eid in records:
            issues.append({"page": 1, "level": "FAIL", "code": "INVALID_EVIDENCE_ID",
                           "detail": f"Duplicate or missing evidence id {eid!r}"})
            continue
        records[eid], errors[eid] = _evidence_record(e, corpus)
    if not plan.get("slides"):
        issues.append({"page": 1, "level": "FAIL", "code": "NO_SLIDES", "detail": "No slides to check"})
    for n, slide in enumerate(plan.get("slides", []), 1):
        def issue(code, detail, level="FAIL"):
            issues.append({"page": n, "level": level, "code": code, "detail": detail})

        slide = _valid_exhibits(slide, issue)
        bindings = slide.get("bindings") or {}
        parts = {}
        for key, text, default, anchor in _parts(slide):
            context = key.split(".")[0]
            ids = _ids(bindings.get(key, bindings.get(key.rsplit(".", 1)[0],
                                                       bindings.get(context, default))))
            parts[key] = str(text), ids, anchor
        for key in bindings.keys() - parts.keys():
            issue("UNKNOWN_BINDING", f"Unrecognized content key {key}")
        used = _ids(slide.get("refs"))
        for _, ids, _ in parts.values():
            used.extend(ids)
        for calc in slide.get("calculations") or []:
            used.extend(x.get("ref") for x in calc.get("operands", []))
        used = _ids(used)
        seen.update(used)
        if not used:
            issue("PAGE_WITHOUT_EVIDENCE", "Provide at least one source for this page")
        for eid in used:
            if eid not in records:
                issue("UNKNOWN_REF", f"Unknown evidence id {eid}")
            for level, code, detail in errors.get(eid, []):
                issue(code, f"{eid}: {detail}", level)
        entries = [records[eid] for eid in used if eid in records]
        quotes = {e["id"]: e["quote"] for e in entries if "lines" in e}
        checks, computed = [], []
        for calc in slide.get("calculations") or []:
            try:
                computed.append(_calculate(calc, quotes))
                counts["calculations"] += 1
                checks.append({"calculation": calc, "status": "RECOMPUTED"})
            except (ValueError, KeyError, TypeError, DecimalException) as error:
                issue("BAD_CALCULATION", str(error))
                checks.append({"calculation": calc, "status": "FAIL", "reason": str(error)})
        mappings = {}
        for key, (text, ids, anchor) in parts.items():
            counts["total_parts"] += 1
            citations = [quotes[eid] for eid in ids if eid in quotes]
            if ids and len(citations) == len(ids):
                counts["bound_parts"] += 1
            elif not ids:
                issue("MISSING_BINDING", f"{key} has no evidence")
            labels, supported = set(), set()
            for eid in ids:
                if eid in quotes:
                    labels.update(_labels(records[eid]["locator"]))
                    labels.update(_labels(quotes[eid]))
                    supported.update(_quantities(quotes[eid]))
                    supported.update(_percent_context(quotes[eid]))
            supported.update(q for q, deps in computed if deps.issubset(ids))
            for label in sorted(_labels(text)):
                if not _compatible(label, labels):
                    issue("FIGURE_TABLE_MISMATCH", f"{key}: {label} unsupported by {ids}")
            unsupported = []
            for q in _quantities(text):
                counts["quantities"] += 1
                if q in supported:
                    continue
                unsupported.append(_qty_str(q))
                counts["unverified_quantities"] += 1
                same = {u for v, u in supported if v == q[0]}
                if same and (not q[1] or "" in same):
                    issue("UNIT_CONTEXT", f"{key}: verify {_qty_str(q)} against header/axis", "UNVERIFIED")
                else:
                    issue("VALUE_OR_UNIT", f"{key}: {_qty_str(q)} not supported by {ids}")
            row_error = _row_problem(anchor, text, citations)
            if row_error:
                issue(row_error, f"{key}: inspect {anchor} against {ids}",
                      "UNVERIFIED" if row_error != "ROW_VALUE" else "FAIL")
            mappings[key] = {"text": text, "refs": ids, "unsupported": unsupported}
        pages.append({"page": n, "kind": slide.get("kind"), "title": slide.get("title"),
                      "claim": slide.get("claim"), "refs": used, "evidence": entries,
                      "bindings": mappings, "calculations": checks,
                      "uncertainty": [v for v in [slide.get("uncertainty"),
                                                  *(e["uncertainty"] for e in entries)] if v]})
    counts["cited_evidence"] = len(seen)
    counts["matched_evidence"] = sum(records.get(eid, {}).get("status") == "TEXT_MATCH" for eid in seen)
    counts["evidence_coverage"] = counts["matched_evidence"] / len(seen) if seen else 0.0
    counts["binding_coverage"] = counts["bound_parts"] / max(1, counts["total_parts"])
    return {"pages": pages, "issues": issues, "metrics": dict(counts),
            "limits": ["Literal matches do not prove entailment, figure identity, axis units, "
                       "uncertainty bounds or suitability for the requested audience. "
                       "Read original figures, sections and limitations. OCR requires visual review."]}


def check(plan, corpus):
    """Report malformed plan data rather than silently suppressing checks."""
    try:
        return _check(plan, corpus)
    except (KeyError, TypeError, ValueError, AttributeError, DecimalException) as error:
        return {"pages": [], "issues": [{"page": 1, "level": "FAIL",
                "code": "INVALID_EVIDENCE_INPUT", "detail": str(error)[:360]}],
                "metrics": {"evidence_coverage": 0.0, "binding_coverage": 0.0},
                "limits": ["Input invalid. Correct the plan and repeat the checks."]}
