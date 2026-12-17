"""Render an editable deck with an actual Office engine. Audit the resulting PDF read-only."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter

from PIL import Image, ImageChops, ImageStat


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _issue(report, level, code, detail, page=0, shape=None):
    item = {"page": page, "level": level, "code": code, "detail": str(detail)[:600]}
    if shape is not None:
        item["shape"] = shape
    report["issues"].append(item)


def _run(args, cwd, timeout=30):
    if timeout <= 0:
        raise RuntimeError("Render time budget exhausted")
    proc = subprocess.Popen(
        [str(a) for a in args], cwd=cwd, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=(os.name != "nt"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        proc.communicate()
        raise RuntimeError(f"{Path(args[0]).name} timed out") from None
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {proc.returncode}: "
                           + (err or out).decode("utf-8", "replace")[-350:])
    return out, err


def _version(tool, tmp, flag="-v"):
    try:
        out, err = _run([tool, flag], tmp, 5)
        return (out or err).decode("utf-8", "replace").strip().splitlines()[0][:160]
    except Exception:
        return "unknown"


def _com_export(progid):
    # Run only in an isolated child. Never act on the active document in an existing UI.
    import win32com.client
    app = win32com.client.DispatchEx(progid)
    doc = None
    old_security = None
    try:
        try:
            old_security = app.AutomationSecurity
            app.AutomationSecurity = 3
        except Exception:
            pass
        version = str(getattr(app, "Version", "unknown"))
        doc = app.Presentations.Open(str(Path("presentation.pptx").resolve()), -1, 0, 0)
        count = doc.Slides.Count
        dest = Path("presentation.pdf").resolve()
        try:
            doc.SaveAs(str(dest), 32)
            if not dest.exists():
                raise RuntimeError("COM did not save output")
        except Exception:
            doc.ExportAsFixedFormat(str(dest), 2)
        print(json.dumps({"version": version, "pages": count}))
    finally:
        # A COM server can be shared even with DispatchEx. Only close our own
        # presentation, then let process exit release the COM references.
        try:
            if doc is not None:
                doc.Close()
        finally:
            if old_security is not None:
                try:
                    app.AutomationSecurity = old_security
                except Exception:
                    pass


def _office(tmp, report, until):
    office = shutil.which("soffice") or shutil.which("libreoffice")
    engines = ([office] if office else []) + (
        ["KWPP.Application", "PowerPoint.Application"] if os.name == "nt" else [])
    if not engines:
        raise RuntimeError("LibreOffice not found on PATH")
    for engine in engines:
        target = tmp / "presentation.pdf"
        target.unlink(missing_ok=True)  # only the private, temporary candidate
        try:
            if engine == office:
                name = "LibreOffice"
                report["versions"][name] = _version(office, tmp, "--version")
                args = [office, "-env:UserInstallation=" + (tmp / "profile").as_uri(),
                        "--headless", "--norestore", "--nofirststartwizard",
                        "--convert-to", "pdf:impress_pdf_Export", "--outdir", ".",
                        "presentation.pptx"]
                _run(args, tmp, until - time.monotonic())
            else:
                name = engine
                data, _ = _run([sys.executable, "-B", Path(__file__).resolve(), "--com", engine],
                               tmp, until - time.monotonic())
                info = json.loads(data.splitlines()[-1])
                report["versions"][name] = info["version"]
                report["metrics"]["office_pages"] = info["pages"]
            with target.open("rb") as f:
                if f.read(5) != b"%PDF-":
                    raise ValueError("Office did not produce a PDF")
            report["engine"] = name
            return
        except Exception as exc:
            report["attempts"].append({"engine": name, "error": str(exc)[:400]})
    raise RuntimeError("; ".join(a["engine"] + " " + a["error"] for a in report["attempts"]))


def _mupdf(report):
    try:
        import pymupdf as mupdf
    except ImportError:
        import fitz as mupdf
    report["versions"]["PyMuPDF"] = mupdf.VersionBind
    return mupdf


def _pngs(tmp, report, timeout):
    """Return actual page indices, not the ordinal positions of files found."""
    if shutil.which("pdftoppm"):
        report["versions"]["pdftoppm"] = _version("pdftoppm", tmp)
        _run(["pdftoppm", "-png", "-scale-to", "1440", "presentation.pdf", "page"], tmp, timeout)
    else:
        with _mupdf(report).open(tmp / "presentation.pdf") as doc:
            until = time.monotonic() + timeout
            for i, page in enumerate(doc, 1):
                if until < time.monotonic():
                    raise RuntimeError("PNG render timed out")
                dpi = max(1, round(1440 * 72 / max(page.rect.width, page.rect.height)))
                page.get_pixmap(dpi=dpi, alpha=False).save(str(tmp / f"page-{i}.png"))
    paths = {int(p.stem.split("-")[-1]): p for p in tmp.glob("page-*.png")}
    if not paths or sorted(paths) != list(range(1, len(paths) + 1)):
        raise RuntimeError("Missing PNG page(s)")
    return dict(sorted(paths.items()))


def _publish(src, dst):
    """Output and temporary directory can be on different volumes."""
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
        path = Path(f.name)
    try:
        shutil.copyfile(src, path)
        os.replace(path, dst)
    finally:
        path.unlink(missing_ok=True)


def render(pptx, out, timeout=100):
    """Use a fresh output directory or inspect report.pdf before reusing old files."""
    start = time.monotonic()
    report = {"issues": [], "versions": {}, "engine": None, "attempts": [],
              "pdf": None, "previews": [], "sha256": {}, "metrics": {"preview_count": 0}}
    stage = "RENDER_FAILED"
    try:
        pptx, out = Path(pptx).resolve(), Path(out).resolve()
        if pptx.suffix.lower() != ".pptx":
            raise ValueError("Expected a macro-free .pptx")
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="sd-export-") as directory:
            tmp = Path(directory)
            shutil.copyfile(pptx, tmp / "presentation.pptx")
            report["sha256"]["pptx"] = _digest(tmp / "presentation.pptx")
            _office(tmp, report, start + timeout)
            pdf = tmp / "presentation.pdf"
            _publish(pdf, out / pdf.name)
            report["pdf"] = pdf.name
            report["sha256"]["pdf"] = _digest(pdf)
            stage = "PREVIEW_FAILED"
            pngs = _pngs(tmp, report, start + timeout - time.monotonic())
            (out / "previews").mkdir(exist_ok=True)
            for i, png in pngs.items():
                rel = f"previews/slide_{i:03d}.png"
                with Image.open(png) as im:
                    im.verify()
                _publish(png, out / rel)
                report["previews"].append(rel)
                report["sha256"][rel] = _digest(png)
            if report["metrics"].get("office_pages", len(pngs)) != len(pngs):
                _issue(report, "FAIL", "PDF_PAGE_COUNT", "Office and PNG page counts differ")
    except Exception as exc:
        _issue(report, "FAIL", stage, exc)
    report["metrics"].update(preview_count=len(report["previews"]),
                             render_seconds=round(time.monotonic() - start, 3))
    return report


def _fonts(tmp, page):
    out, _ = _run(["pdffonts", "-f", page, "-l", page, "presentation.pdf"], tmp, 8)
    records = []
    for line in out.decode("utf-8", "replace").splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 7:
            records.append({"name": re.sub(r"^[A-Z]{6}\+", "", parts[0]),
                            "embedded": parts[-5] == "yes", "unicode": parts[-3] == "yes"})
    return records


def _read_pages(tmp, report):
    if not shutil.which("pdftotext"):
        with _mupdf(report).open(tmp / "presentation.pdf") as doc:
            for p in doc:
                yield (p.rect.width, p.rect.height,
                       [(w[4], *w[:4]) for w in p.get_text("words", sort=True)],
                       [{"name": f[3].split("+")[-1]} for f in p.get_fonts()])
        return
    report["versions"]["pdftotext"] = _version("pdftotext", tmp)
    if shutil.which("pdffonts"):
        report["versions"]["pdffonts"] = _version("pdffonts", tmp)
    raw, _ = _run(["pdftotext", "-enc", "UTF-8", "-bbox", "presentation.pdf", "-"], tmp)
    root = ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", raw))
    for i, page in enumerate(root.iterfind(".//{*}page"), 1):
        words = [(w.text or "", *(float(w.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")))
                 for w in page.iterfind(".//{*}word")]
        fonts = []
        try:
            fonts = _fonts(tmp, i)
        except Exception as exc:
            _issue(report, "UNVERIFIED", "PDF_FONTS_UNKNOWN", exc, i)
        yield float(page.attrib["width"]), float(page.attrib["height"]), words, fonts


def _compact(s):
    return re.sub(r"[\s\u200b\u00ad\u2022\uf0b7\ufeff]", "",
                  unicodedata.normalize("NFKC", str(s))).replace("\u2212", "-")


def _fontkey(s):
    key = re.sub(r"[\s_,-]", "", str(s).casefold())
    key = re.sub(r"(?:regular|bold|italic|medium|light|ps|mt)+$", "", key)
    return {"微软雅黑": "microsoftyahei", "黑体": "simhei", "宋体": "simsun",
            "等线": "dengxian", "楷体": "kaiti", "仿宋": "fangsong",
            "苹方简": "pingfangsc", "思源黑体": "sourcehansanssc"}.get(key, key)


def _check_font(name, fonts):
    if not name or name.startswith("+") or not fonts:
        return None
    key = _fontkey(name)
    return bool(key) and any(_fontkey(f["name"]) == key for f in fonts)


def table_cells(frame, box):
    """Derive cell boxes from the native table's actual grid. Only for unmerged tables."""
    table = frame.find(".//{*}tbl")
    if table is None:
        raise ValueError("No native table")
    widths = [int(c.get("w")) for c in table.findall("./{*}tblGrid/{*}gridCol")]
    rows = table.findall("./{*}tr")
    heights = [int(row.get("h")) for row in rows]
    if not widths or not heights or min(widths + heights) <= 0:
        raise ValueError("Invalid table grid")
    left, top, width, height = map(float, box)
    dx, dy = width / sum(widths), height / sum(heights)
    cells = []
    for i, row in enumerate(rows):
        entries = row.findall("./{*}tc")
        if len(entries) != len(widths):
            raise ValueError("Non-rectangular table")
        x = left
        for j, tc in enumerate(entries):
            if any(k in tc.attrib for k in ("vMerge", "hMerge", "rowSpan", "gridSpan")):
                raise ValueError("Merged-cell check requires visible cell boundaries")
            text = "\n".join("".join(t.text or "" for t in p.findall(".//{*}t"))
                             for p in tc.findall("./{*}txBody/{*}p"))
            run = tc.find(".//{*}rPr")
            pt = int(run.get("sz", 1600)) / 100 if run is not None else 16
            w, h = widths[j] * dx, heights[i] * dy
            cells.append({"name": f"R{i+1}C{j+1}", "text": text, "size": pt,
                          "box": [round(v, 3) for v in (x, top, w, h)]})
            x += w
        top += heights[i] * dy
    return cells


def _check_cells(report, page, name, cells, words):
    """Match tokens by their centres. Allow 2 pt rounding drift, capped for narrow cells."""
    checks = []
    for cell in cells:
        x, y, w, h = cell["box"]
        tx, ty = min(2, w * .04), min(2, h * .07)
        tokens = [s for s, a, b, c, d in words
                  if x - tx <= (a + c) / 2 <= x + w + tx and y - ty <= (b + d) / 2 <= y + h + ty]
        found = _compact("".join(tokens))
        expected = _compact(cell["text"])
        aligned = expected == found
        item = {"cell": cell["name"], "aligned": aligned}
        if not aligned:
            item.update(expected=expected[:90], observed=found[:90])
            # Same Chinese text may be returned in a different order after wrapping.
            # A missing or transposed number always requires a correction.
            numbers = lambda s: re.findall(r"[+\-]?\d+(?:[.,]\d+)*[%‰]?", s)
            uncertain = Counter(expected) == Counter(found) and numbers(expected) == numbers(found)
            _issue(report, "WARNING" if uncertain else "FAIL", "PDF_TABLE_CELL",
                   f"{cell['name']} expected {expected[:90]!r}, observed {found[:90]!r}", page, name)
        checks.append(item)
    return checks


def _match(text, box, size, words):
    """Estimate text coverage with multiplicities. Include glyph bounds, not just origins."""
    x, y, w, h = box
    xs, ys = max(2, 0.12 * size), max(3, 0.25 * size)
    inside, nearby = [], []
    for string, a, b, c, d in words:
        part = _compact(string)
        if not part:
            continue
        # Avoid counting a distant duplicate as the missing label.
        if a > x + w + size or c < x - size or b > y + h + 2 * size or d < y - size:
            continue
        nearby.append(part)
        if b >= y - ys and d <= y + h + ys and a >= x - xs and c <= x + w + xs:
            inside.append(part)
        elif len(part) > 1 and b >= y - ys and d <= y + h + ys and a < x + w and c > x:
            # A CJK word can join two adjacent boxes in the PDF's text layer.
            for j, char in enumerate(part):
                if a + (c - a) * j / len(part) >= x - xs and a + (c - a) * (j + 1) / len(part) <= x + w + xs:
                    inside.append(char)
    expected = _compact(text)
    local = "".join(inside)
    wanted = Counter(expected)
    missing = wanted - Counter(local)
    lost = wanted - Counter("".join(nearby))
    numeric = re.findall(r"[+-]?\d+(?:[.,]\d+)+(?:[Ee][+-]?\d+)?[%‰]?|[+-]?\d+[%‰]",
                         unicodedata.normalize("NFKC", str(text)).replace("\u2212", "-"))
    return {"expected_chars": len(expected), "outside_chars": sum(missing.values()),
            "missing_chars": sum(lost.values()), "missing_sample": "".join(lost.elements())[:40],
            "numbers_not_located": sorted({v for v in numeric if v not in local}),
            "in_order": expected in local}


def _region(im, box, pw, ph, inset):
    x, y, w, h = box
    sx, sy = im.width / pw, im.height / ph
    # Sample inside the frame so an outline alone is not mistaken for a figure.
    delta = min(inset, w * 0.03, h * 0.03)
    region = (max(0, math.floor((x + delta) * sx)), max(0, math.floor((y + delta) * sy)),
              min(im.width, math.ceil((x + w - delta) * sx)),
              min(im.height, math.ceil((y + h - delta) * sy)))
    if region[0] >= region[2] or region[1] >= region[3]:
        raise ValueError("Empty rendered region")
    return im.crop(region)


def _ink(im, box, pw, ph):
    crop = _region(im, box, pw, ph, 2)
    crop.thumbnail((400, 400))
    return round(max(ImageStat.Stat(crop).stddev), 3)


def _contrast_ceiling(im, box, pw, ph):
    """Conservative upper bound over the whole box. High values prove nothing locally."""
    extremes = _region(im, box, pw, ph, 0).getextrema()

    def luminance(index):
        linear = [(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4)
                  for c in (channel[index] / 255 for channel in extremes)]
        return sum(x * y for x, y in zip(linear, (.2126, .7152, .0722)))

    return round((luminance(1) + .05) / (luminance(0) + .05), 3)


def _inspect_page(report, page, width, height, words, fonts, shapes, im):
    item = {"page": page, "width": width, "height": height, "fonts": fonts,
            "checks": [], "pdf_words": len(words)}
    if im is not None:
        item["pixel_size"] = list(im.size)
        item["ink_sd"] = _ink(im, (0, 0, width, height), width, height)
        if item["ink_sd"] < 0.05 and shapes:
            _issue(report, "FAIL", "PDF_PAGE_BLANK", "Rendered page is uniform", page)
    if fonts and any(f.get("embedded") is False for f in fonts):
        _issue(report, "WARNING", "PDF_FONT_UNEMBEDDED",
               [f["name"] for f in fonts if f.get("embedded") is False], page)
    required = Counter()
    for shape in shapes:
        name = shape.get("name", "?")
        kind = shape.get("kind")
        rec = {"name": name, "kind": kind}
        item["checks"].append(rec)
        try:
            box = list(map(float, shape["box"]))
            if len(box) != 4 or not all(map(math.isfinite, box)) or min(box[2:]) <= 0:
                raise ValueError("Expected [x,y,width,height] in pt")
            if kind in ("picture", "chart", "table") and im is not None:
                rec["ink_sd"] = _ink(im, box, width, height)
                if rec["ink_sd"] < 0.05:
                    _issue(report, "FAIL", "PDF_FIGURE_BLANK", "Uniform image region", page, name)
                elif rec["ink_sd"] < 2:
                    _issue(report, "WARNING", "PDF_LOW_VARIATION", "Inspect faint region", page, name)
            text = shape.get("text") or ""
            if not _compact(text) or kind == "picture":
                continue
            size = float(shape.get("size") or 16)
            if im is not None and kind in ("title", "caption", "body") and len(_compact(text)) >= 3:
                limit = 3 if size >= 18 else 4.5
                rec["contrast_ceiling"] = _contrast_ceiling(im, box, width, height)
                if rec["contrast_ceiling"] == 1:
                    _issue(report, "FAIL", "PDF_TEXT_INVISIBLE", "Text region is uniform", page, name)
                elif rec["contrast_ceiling"] < limit:
                    _issue(report, "WARNING", "PDF_LOW_CONTRAST",
                           f"Maximum possible contrast {rec['contrast_ceiling']} < {limit}", page, name)
            font = shape.get("font") or ""
            rec["declared_font"] = font
            rec["family_on_page"] = _check_font(font, fonts)
            if rec["family_on_page"] is False:
                _issue(report, "WARNING", "PDF_FONT_SUBSTITUTION", f"{font} not found on PDF page", page, name)
            required.update(_compact(text))
            if not words:
                continue
            if kind == "table" and shape.get("cells"):
                rec["cells"] = _check_cells(report, page, name, shape["cells"], words)
            rec.update(_match(text, box, size, words))
            if rec["missing_chars"]:
                _issue(report, "FAIL", "PDF_TEXT_MISSING",
                       f"{rec['missing_chars']} missing glyphs near shape: {rec['missing_sample']}", page, name)
            elif rec["outside_chars"]:
                _issue(report, "FAIL", "PDF_TEXT_OVERFLOW",
                       f"{rec['outside_chars']} glyphs found nearby but not within box", page, name)
            elif rec["numbers_not_located"] and kind not in ("table", "chart"):
                _issue(report, "FAIL", "PDF_NUMBER_ORDER",
                       "Recheck numeric tokens " + str(rec["numbers_not_located"]), page, name)
            elif not rec["in_order"] and kind not in ("table", "chart"):
                _issue(report, "WARNING", "PDF_TEXT_ORDER", "Check visible word and number order", page, name)
        except Exception as exc:
            _issue(report, "UNVERIFIED", "PDF_SHAPE_UNKNOWN", exc, page, name)
    if required:
        if not words:
            _issue(report, "UNVERIFIED", "PDF_NO_TEXT_LAYER", "Read raster or verify manually", page)
        else:
            deficit = required - Counter("".join(_compact(w[0]) for w in words))
            item["missing_glyph_count"] = sum(deficit.values())
            if deficit:
                _issue(report, "FAIL", "PDF_PAGE_TEXT_DEFICIT",
                       f"Missing glyphs with multiplicities: {''.join(deficit.elements())[:50]}", page)
    return item


def _preview_image(report, path, saved, page, required):
    if path is None:
        return None
    with Image.open(path) as raw:
        im = raw.convert("RGB")
    if not saved.exists():
        if required:
            _issue(report, "FAIL", "PNG_MISSING", saved.name, page)
    else:
        try:
            with Image.open(saved) as raw:
                prev = raw.convert("RGB")
            if prev.size != im.size or ImageChops.difference(prev, im).getbbox():
                _issue(report, "WARNING", "PNG_PDF_DIFFERENCE",
                       "Pixels differ from local PDF rerender. Check engine and preview provenance", page)
        except Exception as exc:
            _issue(report, "FAIL", "PNG_INVALID", exc, page)
    return im


def audit(pdf, spec):
    """Read-only independent PDF check. Never substitutes the supplied preview for a rerender."""
    start = time.monotonic()
    report = {"issues": [], "versions": {}, "metrics": {}, "pages": []}
    try:
        pdf = Path(pdf).resolve()
        width, height, slides = float(spec["width"]), float(spec["height"]), spec["slides"]
        report["metrics"]["expected_pages"] = len(slides)
        report["sha256"] = _digest(pdf)
        with tempfile.TemporaryDirectory(prefix="sd-qa-") as directory:
            tmp = Path(directory)
            shutil.copyfile(pdf, tmp / "presentation.pdf")
            pngs = {}
            try:
                pngs = _pngs(tmp, report, 60)
                if len(pngs) != len(slides):
                    _issue(report, "FAIL", "PDF_PAGE_COUNT", f"{len(pngs)} rendered, expected {len(slides)}")
            except Exception as exc:
                _issue(report, "UNVERIFIED", "PDF_RASTER_UNKNOWN", exc)
            report["metrics"]["raster_pages"] = len(pngs)
            for i, (pw, ph, words, fonts) in enumerate(_read_pages(tmp, report), 1):
                if abs(pw - width) > 1 or abs(ph - height) > 1:
                    _issue(report, "FAIL", "PDF_SIZE",
                           f"{pw:g} x {ph:g} pt, expected {width:g} x {height:g} pt", i)
                shapes = slides[i - 1]["shapes"] if i <= len(slides) else []
                saved = pdf.parent / "previews" / f"slide_{i:03d}.png"
                im = _preview_image(report, pngs.get(i), saved, i, spec.get("require_previews", True))
                report["pages"].append(_inspect_page(report, i, pw, ph, words, fonts, shapes, im))
            count = len(report["pages"])
            if count != len(slides) or count == 0:
                _issue(report, "FAIL", "PDF_PAGE_COUNT", f"{count} PDF pages, expected {len(slides)}")
            if spec.get("require_previews", True):
                preview_dir = pdf.parent / "previews"
                extras = {p.name for p in preview_dir.glob("slide_*.png")} - {
                    f"slide_{i:03d}.png" for i in range(1, count + 1)}
                if extras:
                    _issue(report, "WARNING", "PNG_EXTRA", sorted(extras))
    except Exception as exc:
        _issue(report, "FAIL" if not Path(pdf).is_file() else "UNVERIFIED", "PDF_AUDIT_FAILED", exc)
    report["fonts"] = sorted({f["name"] for page in report["pages"] for f in page["fonts"]})
    report["metrics"].update(pdf_pages=len(report["pages"]),
                             checked_shapes=sum(len(p["checks"]) for p in report["pages"]),
                             checked_cells=sum(len(c.get("cells", [])) for p in report["pages"] for c in p["checks"]),
                             problems_by_code=dict(Counter(i["code"] for i in report["issues"])),
                             review_pages=sorted({i["page"] for i in report["issues"] if i["page"]}),
                             audit_seconds=round(time.monotonic() - start, 3))
    return report


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--com" and sys.argv[2] in (
            "PowerPoint.Application", "KWPP.Application"):
        _com_export(sys.argv[2])
    elif len(sys.argv) == 3:
        spec = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig"))
        data = audit(Path(sys.argv[1]), spec)
        print(json.dumps(data, ensure_ascii=True, indent=2))
        sys.exit(int(any(i["level"] in ("FAIL", "UNVERIFIED") for i in data["issues"])))
    else:
        sys.exit("Usage: python render.py presentation.pdf shape_spec.json")
