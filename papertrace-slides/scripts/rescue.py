"""Standard-library-only fallback for text edits on an existing macro-free PPTX.

python -B scripts/rescue.py starter.pptx --inspect
python -B scripts/rescue.py plan.json --out /app/output/presentation.pptx

Require every original slide once, in order. For each original, set edits using
a unique shape name or #id. A string replaces the sole text run. A dict like
{"find":"old","replace":"new"} must target one occurrence in a single run.
Use run.py audit separately. Retain external notes, report partial status,
render and inspect manually. This fallback never changes embedded notes.
"""
import argparse
import copy
import json
import posixpath
import shutil
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape
from zipfile import ZipFile


P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def unique(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"Duplicate key {k!r}")
        d[k] = v
    return d


def slide_paths(z):
    names = z.namelist()
    if len(set(names)) != len(names) or any(
            n.lower().endswith("vbaproject.bin") or n.lower().startswith("_xmlsignatures/")
            for n in names):
        raise ValueError("Duplicate ZIP names, signed or macro-enabled PPTX not supported")
    if b"presentationml.presentation.main+xml" not in z.read("[Content_Types].xml"):
        raise ValueError("Only ordinary PPTX starting files are supported")
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    targets = unique((r.get("Id"), posixpath.normpath(posixpath.join("/ppt", r.get("Target")))[1:])
                     for r in rels if r.get("Type", "").endswith("/slide")
                     and r.get("TargetMode", "Internal") == "Internal")
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    paths = [targets[s.get(R+"id")] for s in pres.findall(f"{P}sldIdLst/{P}sldId")]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("No slides or duplicate slide references")
    return paths


def spans(data, root):
    # Keep the rest of the XML byte-identical, including namespace prefixes used
    # in compatibility attributes. Never reserialize the entire XML tree.
    data.decode("utf-8")
    parser = expat.ParserCreate(namespace_separator="}")
    ranges = []
    def start(name, attrs):
        if "{"+name == A+"t":
            p = data.index(b">", parser.CurrentByteIndex) + 1
            ranges.append([p, None])
    def stop(name):
        if "{"+name == A+"t":
            ranges[-1][1] = parser.CurrentByteIndex
    parser.StartElementHandler = start
    parser.EndElementHandler = stop
    parser.Parse(data, True)
    return dict(zip(root.iter(A+"t"), ranges, strict=True))


def slide(data, edits):
    root = ET.fromstring(data)
    if root.tag != P+"sld":
        raise ValueError("Unexpected slide component")
    shapes, listing = [], []
    for nv in root.iter(P+"cNvPr"):
        shapes.append((nv, nv.get("name"), "#"+nv.attrib["id"]))
    text = {}
    for s in root.iter(P+"sp"):
        nv = s.find(f"{P}nvSpPr/{P}cNvPr")
        body = s.find(P+"txBody")
        if nv is None or body is None:
            continue
        runs = body.findall(f"{A}p/{A}r/{A}t")
        text[nv] = (body, runs)
        listing.append({"name": nv.get("name"), "id": "#"+nv.attrib["id"],
                        "runs": [r.text or "" for r in runs]})
    if not edits:
        return data, listing
    offsets = spans(data, root)
    changes, seen = [], set()
    for key, v in edits.items():
        matches = [nv for nv, name, sid in shapes if key in (name, sid)]
        if len(matches) != 1 or matches[0] not in text or matches[0] in seen:
            raise ValueError(f"{key!r} must identify exactly one unused text shape")
        seen.add(matches[0])
        body, runs = text[matches[0]]
        if isinstance(v, str):
            if (len(runs) != 1 or len(body.findall(A+"p")) != 1
                    or body.find(".//"+A+"fld") is not None or body.find(".//"+A+"br") is not None):
                raise ValueError(f"{key}: use a single-run find/replace instead")
            target, value = runs[0], v
        elif isinstance(v, dict) and set(v) == {"find", "replace"}:
            needle = v["find"]
            if not isinstance(needle, str) or not needle or sum(
                    (r.text or "").count(needle) for r in runs) != 1:
                raise ValueError(f"{key}: phrase must match once within one run")
            target = next(r for r in runs if needle in (r.text or ""))
            value = target.text.replace(needle, v["replace"])
        else:
            raise ValueError(f"{key}: only text edits are supported")
        a, b = offsets[target]
        if data[a-2:a] == b"/>" or b < a or b"<" in data[a:b] or any(ord(c)<32 for c in value):
            raise ValueError(f"{key}: only plain single-line runs are supported")
        if value != (target.text or ""):
            changes.append((a, b, escape(value).encode("utf-8")))
    for start, end, encoded in sorted(changes, reverse=True):
        data = data[:start]+encoded+data[end:]
    ET.fromstring(data)
    return data, listing


def rescue(plan_path, out):
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    source = (plan_path.parent / plan["starter"]).resolve()
    if plan.get("template") and (plan_path.parent / plan["template"]).resolve() != source:
        raise ValueError("Fallback cannot apply a second template")
    if out.exists() or out.suffix.lower() != ".pptx":
        raise ValueError("Choose a new .pptx path")
    patches = {}
    with ZipFile(source) as z, tempfile.TemporaryFile() as tmp:
        parts = slide_paths(z)
        for i, (part, spec) in enumerate(zip(parts, plan["slides"], strict=True), 1):
            if type(spec.get("original")) is not int or spec["original"] != i or any(
                    spec.get(k) for k in ("relayout", "image", "image2", "flow", "chart", "table", "replace_notes")):
                raise ValueError(f"Slide {i}: only same-order original slides with text edits supported")
            old = z.read(part)
            changed, _ = slide(old, spec.get("edits", {}))
            if old != changed:
                patches[part] = changed
        if not patches:
            raise ValueError("No changes to apply")
        with ZipFile(tmp, "w") as dest:
            dest.comment = z.comment
            for entry in z.infolist():
                name = entry.filename
                dest.writestr(copy.copy(entry), patches[name] if name in patches else z.read(entry))
        with ZipFile(tmp) as check:
            if check.testzip() or slide_paths(check) != parts:
                raise ValueError("ZIP or slide order verification failed")
        tmp.seek(0)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as f:
            shutil.copyfileobj(tmp, f)
    return {"status": "partial", "changed_parts": list(patches),
            "warning": "Only edits applied. Layout, styles, embedded notes and theme unchanged. "
                       "Check remaining constraints, external notes, scientific support and rendered output."}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--out", type=Path)
    args = cli.parse_args()
    try:
        if args.inspect:
            with ZipFile(args.input) as z:
                result = [{"original": i, "shapes": slide(z.read(p), {})[1]}
                          for i, p in enumerate(slide_paths(z), 1)]
        else:
            result = rescue(args.input, args.out)
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except Exception as exc:
        raise SystemExit(f"{type(exc).__name__}: {exc}")
