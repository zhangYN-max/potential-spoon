"""Reopen serialized slides and inspect a real export. No Office state is assumed."""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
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


def _chart_values(obj, spec, row, page, error, warn):
    """Check native plotted series rather than relying on their visible labels."""
    data = spec.get("chart")
    if not data or obj.name != "P2D.chart":
        return
    try:
        chart = obj.chart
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
        warn(page + "chart cache could not be checked: " + str(exc))


def _inspect(slide, spec, idx, report, size, min_pt):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    row = {"page": idx, "id": spec.get("id"), "layout": slide.slide_layout.name,
           "text_shapes": 0, "charts": 0, "tables": 0, "images": 0,
           "font_names": [], "font_sizes_pt": [], "shape_checks": []}
    report["slides"].append(row)
    warn, error = report["warnings"].append, report["errors"].append
    page = f"p{idx} "
    expected, boxes, names, pts, edits = [], [], set(), set(), {}
    top_level = {s.shape_id for s in slide.shapes}
    if len(top_level) < len(slide.shapes):
        warn(page + "duplicate shape IDs")
    if slide._element.get("show") in ("false", "0"):
        warn(page + "hidden slide, verify playback and PDF page mapping")
    for obj in _shapes(slide.shapes):
        edits[obj.name] = edits[f"#{obj.shape_id}"] = obj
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
            _chart_values(obj, spec, row, page, error, warn)
        elif obj.shape_type == MSO_SHAPE_TYPE.PICTURE:
            row["images"] += 1
            if obj.name == "P2D.image":
                row["image_sha256"] = hashlib.sha256(obj.image.blob).hexdigest()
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
        if sizes and min_pt and min(sizes) < min_pt and obj.name not in ("P2D.source", "P2D.caption"):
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
        row["shape_checks"].append({"name": obj.name, "xywh_pt": [x, y, w, h]})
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
        visible = _compact(" ".join(expected))
        for value in [spec.get("title", ""), *spec.get("points", [])]:
            if _compact(value) not in visible:
                error(page + "missing native text: " + str(value)[:72])
    else:
        for name, value in (spec.get("edits") or {}).items():
            obj = edits.get(name)
            if obj is None:
                error(page + "edited shape missing: " + name)
            elif isinstance(value, str):
                if _compact(value) != _compact(obj.text):
                    error(page + "saved edit differs for " + name)
            elif "find" in value:
                if _compact(value["replace"]) not in _compact(obj.text):
                    error(page + "missing replacement in " + name)
            elif "cell" in value:
                if _compact(value["text"]) != _compact(obj.table.cell(*value["cell"]).text):
                    error(page + "wrong table edit in " + name)
            elif "image" in value:
                row.setdefault("edited_images", {})[name] = hashlib.sha256(obj.image.blob).hexdigest()
    for feature in ("chart", "image", "table"):
        if spec.get(feature) and not row[feature + "s"]:
            error(page + "missing " + feature)
    frame = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    notes = frame.text if frame else ""
    row["notes_characters"] = len(notes.strip())
    if not notes.strip():
        error(page + "no native notes")
    for key in ("notes", "transition"):
        if spec.get(key) and _compact(spec[key]) not in _compact(notes):
            error(page + "missing from native notes: " + key)
    for ref in spec.get("evidence", []):
        if not re.search(r"(?<!\w)" + re.escape(str(ref)) + r"(?!\w)", notes):
            warn(page + "check notes evidence " + str(ref))
    return expected


def _read_deck(plan, src, report):
    from pptx import Presentation, __version__
    with ZipFile(src) as z:
        bad = z.testzip()
        if bad:
            raise ValueError("invalid ZIP checksum: " + bad)
    prs = Presentation(str(src))
    report["reader"] = "python-pptx " + __version__
    report["size_pt"] = size = [round(n / 12700, 2) for n in (prs.slide_width, prs.slide_height)]
    specs = plan["slides"]
    if len(prs.slides) != len(specs) or not len(prs.slides):
        report["errors"].append(f"PPTX count {len(prs.slides)}, planned {len(specs)}")
    texts = []
    for n, slide in enumerate(prs.slides, 1):
        spec = specs[n-1] if n <= len(specs) else {}
        texts.append(_inspect(slide, spec, n, report, size, spec.get("style", {}).get(
            "min_pt", plan.get("constraints", {}).get("min_pt"))))
    return texts


def compare_starter(starter, final, plan):
    """Compare retained shapes, including tables that were intentionally not reauthored."""
    from lxml import etree
    from pptx import Presentation
    before, after = Presentation(starter), Presentation(final)
    result = {"warnings": [], "errors": [], "pages": []}
    def signature(shape):
        return hashlib.sha256(etree.tostring(shape.element, method="c14n", exclusive=True)).hexdigest()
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
        a, b = before.slides[spec["original"]-1], after.slides[i]
        dest = {x.shape_id:x for x in _shapes(b.shapes)}
        row = {"id":spec["id"], "original":spec["original"], "unchanged":[], "edited":[],
               "protected_differences":[], "native_tables":[]}
        for obj in _shapes(a.shapes):
            ident = "#"+str(obj.shape_id)
            new = dest.get(obj.shape_id)
            if new is None:
                result["errors"].append(spec["id"]+" missing starter object "+ident)
                continue
            if obj.name in spec.get("edits",{}) or ident in spec.get("edits",{}):
                row["edited"].append(ident)
            elif signature(obj) == signature(new):
                row["unchanged"].append(ident)
            else:
                row["protected_differences"].append(ident)
                result["warnings"].append(spec["id"]+" check unrequested change "+ident)
            if new.has_table:
                row["native_tables"].append({"object":ident,"values":[[c.text for c in r.cells] for r in new.table.rows]})
        result["pages"].append(row)
    return result


def _read_pdf(pdf, tmp):
    """Return page texts, PDF font names, PNG paths, reader label, and embedding exceptions."""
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
            for i, page in enumerate(doc, 1):
                paths.append(tmp / f"page-{i:03d}.png")
                scale = 1440 / max(page.rect.width, page.rect.height)
                page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(str(paths[-1]))
                texts.append(page.get_text())
                for data in page.get_fonts():
                    fonts.add(data[3])
                    if data[1] == "n/a":
                        unembedded.add(data[3])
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
        if shutil.which("pdffonts"):
            try:
                rows = _run("pdffonts", pdf).splitlines()[2:]
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                rows = []
            for line in rows:
                cols = line.split()
                if len(cols) >= 6:
                    fonts.add(cols[0])
                    if cols[-5] == "no":
                        unembedded.add(cols[0])
        return texts, fonts, paths, "Poppler", unembedded
    import pdfplumber
    import pypdfium2
    texts, fonts, paths = [], set(), []
    with pdfplumber.open(pdf) as doc, pypdfium2.PdfDocument(pdf) as images:
        for i, page in enumerate(doc.pages):
            fonts.update(ch["fontname"] for ch in page.chars if ch.get("fontname"))
            texts.append(page.extract_text() or "")
            paths.append(tmp / f"page-{i+1:03d}.png")
            p = images[i]
            p.render(scale=1440 / max(p.get_size())).to_pil().save(paths[-1])
            p.close()
    return texts, fonts, paths, "pdfplumber + pypdfium2", None


def _compare_pdf(pdf, report, expected, preferred):
    from PIL import Image
    warn, error = report["warnings"].append, report["errors"].append
    folder = pdf.parent / "previews"
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=pdf.parent, prefix="raster-") as t:
        texts, fonts, images, engine, unembedded = _read_pdf(pdf, Path(t))
        report.update(pdf_pages=len(images), pdf_reader=engine, pdf_fonts=sorted(fonts),
                      pdf_unembedded=sorted(unembedded) if unembedded is not None else None)
        if not images or len(images) != len(report["slides"]):
            error(f"PDF pages {len(images)}, PPTX slides {len(report['slides'])}")
        if unembedded:
            warn("Check PDF portability, unembedded fonts: " + ", ".join(sorted(unembedded)))
        if len(texts) != len(images):
            warn("Incomplete PDF text extraction")
        if not fonts:
            warn("No usable PDF font inventory")
        requested = {font for s in report["slides"] for font in s["font_names"]}
        if preferred:
            requested.add(preferred)
        for font in sorted(requested):
            if fonts and not any(_family(font) in _family(n) for n in fonts):
                warn("Possible fallback or font alias in PDF: " + font)
        for i, path in enumerate(images):
            page = f"p{i+1} "
            dest = folder / f"page-{i+1:03d}.png"
            with Image.open(path) as im:
                w, h = report["size_pt"]
                if abs(im.width * h / (im.height * w) - 1) > .01:
                    warn(page + "PDF aspect ratio differs from PPTX")
                lo, hi = im.convert("L").getextrema()
                if hi - lo < 10:
                    warn(page + "near-blank raster")
            path.replace(dest)
            if i >= len(report["slides"]):
                continue
            row = report["slides"][i]
            row["preview"] = "previews/" + dest.name
            if i < len(texts):
                actual = _compact(texts[i])
                if "\ufffd" in actual or "\x00" in actual:
                    warn(page + "possible missing glyph or broken PDF character map")
                missing = []
                for item in expected[i]:
                    for line in item.splitlines():
                        needle = _compact(line)
                        if needle and needle not in actual:
                            missing.append(line[:80])
                row["pdf_text_misses"] = missing
                if missing:
                    warn(page + f"{len(missing)} native lines not recovered intact from PDF, inspect: " + missing[0])
        report["previews"] = len(images)


def review(plan, out: Path, render=True):
    """Read-only with respect to PPTX. External PDF reuse requires explicit render=False."""
    out = Path(out).resolve()
    src, pdf = out / "presentation.pptx", out / "presentation.pdf"
    report = {"warnings": [], "errors": [], "slides": [], "rendered": False,
              "renderer": None, "previews": 0, "visual_review": "see run_report.json for signoff"}
    try:
        expected = _read_deck(plan, src, report)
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
        report["rendered"] = True
    except Exception as exc:
        report["warnings"].append(f"Export unavailable: {type(exc).__name__}: {exc}")
        return report
    try:
        _compare_pdf(pdf, report, expected, plan.get("constraints", {}).get("font"))
    except Exception as exc:
        report["warnings"].append(f"PDF preview/check incomplete: {type(exc).__name__}: {exc}")
    return report
