"""Local evidence discovery. Page text is a search aid, not a scientific verdict."""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def _digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd, timeout=60):
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, stdin=subprocess.DEVNULL)
    diag = proc.stderr.decode("utf-8", "replace").strip()[:500]
    if proc.returncode:
        raise RuntimeError(diag or f"{cmd[0]} failed ({proc.returncode})")
    return proc.stdout, diag


def _pdf(path, warnings):
    failures = []
    if shutil.which("pdftotext"):
        try:
            data, diag = _run(["pdftotext", "-enc", "UTF-8", str(path), "-"])
            if diag:
                warnings.append(diag)
            # Strip only the final separator. Empty physical pages must keep their slots.
            pages = data.decode("utf-8", "replace").replace("\r\n", "\n").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            if pages:
                return pages, "pdftotext"
        except Exception as exc:
            failures.append(str(exc))
    try:
        import fitz
        with fitz.open(str(path)) as doc:
            if doc.needs_pass:
                raise ValueError("encrypted PDF requires an authorized readable copy")
            return [p.get_text("text") for p in doc], "PyMuPDF"
    except Exception as exc:
        failures.append(str(exc))
    try:
        import pdfplumber
        with pdfplumber.open(str(path)) as doc:
            pages = []
            for page in doc.pages:
                pages.append(page.extract_text() or "")
                if hasattr(page, "close"):
                    page.close()
            return pages, "pdfplumber"
    except Exception as exc:
        failures.append(f"{type(exc).__name__} {exc}")
    raise ValueError("PDF unavailable (check encryption, corruption and readers): "
                     + " | ".join(failures))


def _docx(path):
    # Preserve embedded tables in document order. Headers/footers/footnotes are separate parts.
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    def visit(node):
        name = node.tag.removeprefix(ns)
        if name in ("del", "moveFrom"):
            return ""
        if name == "t":
            return node.text or ""
        if name in ("br", "cr"):
            return "\n"
        if name == "tab":
            return "\t"
        s = "".join(visit(c) for c in node)
        if name == "tc":
            return s.rstrip("\n") + "\t"
        return s + ("\n" if name in ("p", "tr") else "")
    return visit(root)


def _shape_info(s):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    def pt(value):
        return round(value / 12700, 2) if value is not None else None
    info = {"name": s.name, "id": s.shape_id, "type": str(s.shape_type),
            "xywh_pt": [pt(v) for v in (s.left, s.top, s.width, s.height)]}
    if s.is_placeholder:
        info.update(ph=s.placeholder_format.idx, ph_type=str(s.placeholder_format.type))
    if s.has_text_frame:
        info["text"] = s.text
        fonts = set()
        for p in s.text_frame.paragraphs:
            for r in p.runs:
                if r.font.name or r.font.size:
                    fonts.add((r.font.name, pt(r.font.size)))
        if fonts:
            info["explicit_fonts"] = sorted(fonts, key=str)
    if s.has_table:
        info["table"] = [[c.text for c in row.cells] for row in s.table.rows]
    if s.has_chart:
        info["chart"] = str(s.chart.chart_type)
        info["series"] = [{"name": series.name, "values": list(series.values)}
                          for series in s.chart.series]
        if s.chart.has_title and s.chart.chart_title.has_text_frame:
            info["chart_title"] = s.chart.chart_title.text_frame.text
        try:
            info["categories"] = [str(c.label) for c in s.chart.plots[0].categories]
        except (ValueError, TypeError, AttributeError):
            pass
    if s.shape_type == MSO_SHAPE_TYPE.GROUP:
        info["children"] = [_shape_info(child) for child in s.shapes]
    return info


def _slide_text(shapes):
    for s in shapes:
        if s.get("text"):
            yield s["text"]
        for row in s.get("table", []):
            yield "\t".join(row)
        for key in ("chart_title", "categories", "series"):
            if key in s:
                yield json.dumps(s[key], ensure_ascii=False)
        yield from _slide_text(s.get("children", []))


def _theme(master):
    """Resolve master-specific theme data instead of assuming theme1.xml."""
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    part = master.part.part_related_by(RT.THEME)
    root = ET.fromstring(part.blob)
    theme = {"name": root.get("name"), "base_colors": {}, "font_scheme": {}}
    for scheme in root.iter(ns + "clrScheme"):
        for color in scheme:
            if len(color):
                theme["base_colors"][color.tag.split("}")[-1]] = (
                    color[0].get("lastClr") or color[0].get("val"))
    for k in ("majorFont", "minorFont"):
        theme["font_scheme"][k] = {
            f.get("script", f.tag.split("}")[-1]): f.get("typeface")
            for family in root.iter(ns + k) for f in family
            if f.get("typeface") and f.get("script") in (None, "Hans", "Hant", "Jpan", "Hang")
        }
    return theme


def _pptx(path, warnings):
    if path.suffix.lower() == ".potx":
        if __package__:
            from .deck import _load
        else:
            from deck import _load
        prs = _load(path)
    else:
        from pptx import Presentation
        prs = Presentation(str(path))
    def shapes(obj):
        result = []
        for shape in obj.shapes:
            try:
                result.append(_shape_info(shape))
            except Exception as exc:
                warnings.append(f"Inspect {obj.part.partname} / {shape.name} visually: {exc}")
                result.append({"name": shape.name, "id": shape.shape_id,
                               "text": shape.text if shape.has_text_frame else ""})
        return result
    inventory = {"size_pt": [prs.slide_width.pt, prs.slide_height.pt],
                 "masters": [], "slides": []}
    layout_map = {}
    for m, master in enumerate(prs.slide_masters):
        layouts = []
        for i, layout in enumerate(master.slide_layouts):
            layouts.append({"layout": i, "name": layout.name, "shapes": shapes(layout)})
            layout_map[layout.part.partname] = (m, i)
        try:
            theme = _theme(master)
        except Exception as exc:
            theme = None
            warnings.append(f"Master {m} theme unknown: {exc}")
        inventory["masters"].append({"master": m, "shapes": shapes(master),
                                     "layouts": layouts, "theme": theme})
    pages = []
    for i, slide in enumerate(prs.slides, 1):
        m, j = layout_map.get(slide.slide_layout.part.partname, (None, None))
        row = {"original": i, "master": m, "layout": j, "shapes": shapes(slide),
               "hidden": slide._element.get("show") in ("0", "false")}
        if slide.has_notes_slide:
            tf = slide.notes_slide.notes_text_frame
            row["notes"] = tf.text if tf else ""
        pages.append("\n".join(_slide_text(row["shapes"])))
        inventory["slides"].append(row)
    return pages, inventory


ANCHOR = re.compile(r"(?i)^\s*(?:#{1,6}\s+|(?:fig(?:ure)?s?\.?|tab(?:le)?s?\.?|"
                    r"eq(?:uation)?\.?|图|表|式|附图|附表)\s*\(?[A-Z]?\d|"
                    r"(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|introduction|methods?|results?|"
                    r"conclusions?|limitations?|discussion|references)\b|摘要|引言|结论|讨论|局限|参考文献)")


def extract(path, work):
    """Return all text in physical page order, or one logical page for unpaginated material."""
    path = Path(path).resolve()
    result = {"path": str(path), "pages": [], "warnings": [], "anchors": [],
              "status": "failed", "method": None, "sha256": None}
    w = result["warnings"]
    try:
        if not path.is_file():
            result["status"] = "missing"
            raise FileNotFoundError(str(path))
        result["sha256"] = _digest(path)
        ext = path.suffix.lower()
        if ext == ".pdf":
            pages, method = _pdf(path, w)
            sparse = [i for i, t in enumerate(pages, 1)
                      if len(re.sub(r"\s+", "", t)) < 20 or t.count("\ufffd") >= 3]
            if sparse:
                w.append(f"Sparse/garbled PDF pages {sparse}. Check visual source; OCR if needed.")
        elif ext == ".docx":
            pages, method = [_docx(path)], "docx-main-xml"
        elif ext in (".pptx", ".potx"):
            pages, result["inventory"] = _pptx(path, w)
            method = "python-pptx"
        elif ext in (".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp", ".bmp"):
            from PIL import Image
            with Image.open(path) as im:
                result["size_px"] = list(im.size)
                im.verify()
            pages, method = [""], "image"
            w.append("Inspect visually. This source has no verified text layer.")
        elif ext in (".txt", ".md", ".markdown", ".tex", ".rst", ".json", ".jsonl",
                     ".csv", ".tsv", ".yaml", ".yml", ".bib"):
            raw = path.read_bytes()
            method = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            contents = raw.decode(method).replace("\r\n", "\n")
            if ext == ".json":
                contents = json.dumps(json.loads(contents), ensure_ascii=False, indent=2)
            pages = contents.split("\f")
        else:
            raise ValueError(f"Unsupported suffix {ext}. Use the actual source reader.")
        result.update(pages=pages, method=method)
        if not any(p.strip() for p in pages) and method not in ("python-pptx", "image"):
            w.append("No usable text. Obtain a readable copy or inspect the page images.")
        result["anchors"] = [{"page": n, "line": j, "snippet": line.strip()[:160]}
                             for n, page in enumerate(pages, 1)
                             for j, line in enumerate(page.splitlines(), 1)
                             if ANCHOR.search(line)]
        result["status"] = "partial" if w else "ok"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        w.append(result["error"])
    return result


def _render(path, page, dpi):
    from PIL import Image
    if page < 1 or not 36 <= dpi <= 600:
        raise ValueError("Use a 1-based page and 36–600 dpi")
    errors = []
    if shutil.which("pdftoppm"):
        try:
            with tempfile.TemporaryDirectory() as d:
                prefix = Path(d) / "page"
                _run(["pdftoppm", "-cropbox", "-f", str(page), "-l", str(page),
                      "-singlefile", "-r", str(dpi), "-png", str(path), str(prefix)])
                with Image.open(prefix.with_suffix(".png")) as im:
                    return im.copy(), "pdftoppm"
        except Exception as exc:
            errors.append(str(exc))
    try:
        import fitz
        with fitz.open(str(path)) as doc:
            pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples), "PyMuPDF"
    except Exception as exc:
        errors.append(str(exc))
    try:
        import pypdfium2
        with pypdfium2.PdfDocument(str(path)) as doc:
            return doc[page - 1].render(scale=dpi / 72).to_pil().copy(), "pypdfium2"
    except Exception as exc:
        errors.append(str(exc))
    raise ValueError("Cannot render page: " + " | ".join(errors))


def crop(path, page, box, out, dpi=180):
    path, out = Path(path).resolve(), Path(out).resolve()
    x, y, r, b = box
    if path == out or not (0 <= x < r <= 1 and 0 <= y < b <= 1 and out.suffix.lower() == ".png"):
        raise ValueError("Expected a normalized left top right bottom box and PNG output")
    im, renderer = _render(path, page, dpi)
    rect = [math.floor(x * im.width), math.floor(y * im.height),
            math.ceil(r * im.width), math.ceil(b * im.height)]
    out.parent.mkdir(parents=True, exist_ok=True)
    im.crop(rect).save(out, dpi=(dpi, dpi))
    record = {"source": path.name, "source_sha256": _digest(path), "page": page,
              "box": list(box), "page_px": list(im.size), "crop_px": rect, "dpi": dpi,
              "renderer": renderer, "image": out.name, "image_sha256": _digest(out)}
    out.with_suffix(".png.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    return record


def locate(path, page):
    """Return text-line geometry to help choose a crop; labels alone do not bound figures."""
    if page < 1:
        raise ValueError("Page numbering begins at 1")
    if not shutil.which("pdftotext"):
        raise RuntimeError("locate requires Poppler pdftotext. Use a full-page crop instead.")
    blob, diag = _run(["pdftotext", "-bbox-layout", "-cropbox", "-f", str(page),
                       "-l", str(page), str(Path(path).resolve()), "-"])
    pdf_page = ET.fromstring(blob).find(".//{*}page")
    if pdf_page is None:
        raise ValueError("No PDF page returned")
    width, height = float(pdf_page.get("width")), float(pdf_page.get("height"))
    lines = []
    for line in pdf_page.findall(".//{*}line"):
        box = [round(float(line.get(k)) / dim, 5) for k, dim in
               zip(("xMin", "yMin", "xMax", "yMax"), (width, height, width, height))]
        text = " ".join("".join(w.itertext()) for w in line.findall("./{*}word"))
        lines.append({"box": box, "text": text, "anchor": bool(ANCHOR.search(text))})
    return {"page": page, "size_pt": [width, height], "lines": lines, "diagnostic": diag}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="op", required=True)
    read = commands.add_parser("inspect")
    read.add_argument("paths", nargs="+", type=Path)
    read.add_argument("--work", required=True, type=Path)
    for op in ("crop", "ocr", "locate"):
        cmd = commands.add_parser(op)
        cmd.add_argument("path", type=Path)
        cmd.add_argument("--page", type=int, required=True)
        cmd.add_argument("--out", required=True, type=Path)
        if op == "locate":
            continue
        cmd.add_argument("--dpi", type=int, default=180 if op == "crop" else 300)
        if op == "crop":
            cmd.add_argument("--box", nargs=4, type=float, default=[0, 0, 1, 1])
        else:
            cmd.add_argument("--lang", default="eng")
    args = parser.parse_args()
    if args.op == "inspect":
        args.work.mkdir(parents=True, exist_ok=True)
        rc = 0
        for path in args.paths:
            info = extract(path, args.work)
            out = args.work / f"{path.stem}-{(info['sha256'] or 'missing')[:12]}.json"
            out.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps(dict(file=str(out), pages=len(info["pages"]),
                                  status=info["status"], warnings=info["warnings"])))
            if info["status"] in ("missing", "failed"):
                rc = 1
        return rc
    if args.op == "crop":
        print(json.dumps(crop(args.path, args.page, args.box, args.out, args.dpi)))
        return 0
    if args.op == "locate":
        if args.out.suffix.lower() != ".json" or args.out.resolve() == args.path.resolve():
            raise ValueError("Use a separate .json file")
        data = locate(args.path, args.page)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"lines": len(data["lines"]),
                          "anchors": [r for r in data["lines"] if r["anchor"]][:12]}))
        return 0
    if not shutil.which("tesseract"):
        raise RuntimeError("Tesseract unavailable. Inspect the page image or request a transcript.")
    if args.out.suffix.lower() != ".txt" or args.out.resolve() == args.path.resolve():
        raise ValueError("Use a separate .txt file for OCR")
    with tempfile.TemporaryDirectory() as tmp:
        if args.path.suffix.lower() == ".pdf":
            raster, _ = _render(args.path.resolve(), args.page, args.dpi)
            source = Path(tmp) / "page.png"
            raster.save(source)
        else:
            if args.page != 1:
                raise ValueError("Use page 1 for a single image")
            source = args.path.resolve()
        data, diag = _run(["tesseract", str(source), "stdout", "-l", args.lang])
        if not data.strip():
            raise ValueError("No OCR text recovered")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data.decode("utf-8"), encoding="utf-8")
        print(json.dumps(dict(status="unverified OCR", page=args.page, warning=diag)))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(f"{type(exc).__name__}: {exc}")
