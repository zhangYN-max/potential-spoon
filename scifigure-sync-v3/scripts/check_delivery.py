#!/usr/bin/env python3
"""Offline preflight. Check the actual result; never generate or repair it."""

import argparse
import base64
from io import BytesIO
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, unquote_to_bytes, urlsplit

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


def read_json(path):
    def object_pairs(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate JSON key")
        return dict(pairs)

    def invalid(token):
        raise ValueError(f"not a JSON number: {token}")

    return json.loads(path.read_text("utf-8-sig"), object_pairs_hook=object_pairs,
                      parse_constant=invalid)


def walk(value):
    """Visit nested objects, lists and leaves without assuming a field layout."""
    yield value
    if isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            yield from walk(child)


def subset(value, schema, location, error):
    """Basic assertions only. Unsupported keywords cannot establish a pass."""
    if not isinstance(schema, dict) or "$ref" in schema:
        return
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "number": (int, float), "integer": int, "null": type(None)}
    kind = schema.get("type")
    if isinstance(kind, str) and kind in types:
        valid = type(value) in (int, float) if kind == "number" else type(value) is types[kind]
        if kind == "integer" and isinstance(value, float) and value.is_integer():
            valid = True
        if not valid:
            error(f"{location}: expected {kind}")
            return
    if "const" in schema and value != schema["const"]:
        error(f"{location}: const mismatch")
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        error(f"{location}: outside enum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                error(f"{location}: missing field {key}")
        props = schema.get("properties", {})
        for key, child in value.items():
            if key in props:
                subset(child, props[key], f"{location}.{key}", error)
            elif schema.get("additionalProperties") is False and "patternProperties" not in schema:
                error(f"{location}: extra field {key}")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            error(f"{location}: array length {len(value)} outside bounds")
        if schema.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in value}) < len(value):
            error(f"{location}: duplicate items")
        if "prefixItems" not in schema:
            for index, item in enumerate(value):
                subset(item, schema.get("items"), f"{location}[{index}]", error)


def schema_check(result, schema, error, warn):
    # No local files or network fetches for schema references. In particular,
    # never fall back to a validator's default remote resolver.
    external = any(not str(obj[key]).startswith("#") for obj in walk(schema)
                   if isinstance(obj, dict) for key in ("$ref", "$dynamicRef", "$recursiveRef")
                   if key in obj)
    if external:
        reason = "external schema reference disabled"
    else:
        try:
            from jsonschema.validators import validator_for
            from referencing import Registry
            cls = validator_for(schema)
            cls.check_schema(schema)
            validator = cls(schema, registry=Registry())
            problems = list(validator.iter_errors(result))
        except Exception as exc:
            reason = f"schema validator unavailable or incompatible ({type(exc).__name__})"
        else:
            print(f"Schema: {cls.__name__} (structural checks, no format assertions)")
            for issue in problems:
                error(f"{issue.json_path}: {issue.message[:300]}")
            return
    warn(f"PARTIAL: {reason}. Only basic types, keys, values and arrays checked.")
    try:
        subset(result, schema, "$", error)
    except (TypeError, ValueError, AttributeError):
        warn("Unsupported schema shape; check all constraints manually.")


def contract_check(result, contract, error, warn):
    """Return only explicitly required file names; prose and alternatives are not schemas."""
    if not isinstance(contract, dict):
        warn("PARTIAL: no structured output_contract. Compare explicit rules with case/task.")
        return []
    files = []
    for key in ("required_files", "required_paths"):
        items = contract.get(key)
        if isinstance(items, list):
            files.extend(x for x in items if isinstance(x, str) and
                         re.fullmatch(r"[^*?{}|<>\n]+\.\w+", x))
    names = contract.get("required_fields")
    if isinstance(names, list):
        for key in names:
            if isinstance(key, str) and key not in result:
                error(f"missing required field: {key}")
    for schema in (contract, contract.get("result_schema"), contract.get("schema"),
                   contract.get("result.json")):
        if isinstance(schema, dict) and (schema.get("type") == "object" or
                isinstance(schema.get("properties"), dict) or
                any(k in schema for k in ("$schema", "$ref", "allOf", "anyOf", "oneOf"))):
            schema_check(result, schema, error, warn)
            if schema is not contract or names is not None or files:
                warn("Also check non-schema contract instructions manually.")
            return files
    if isinstance(contract.get("required"), list):
        subset(result, {"required": [x for x in contract["required"] if isinstance(x, str)]},
               "$", error)
    elif names is None:
        candidates = sorted(set(contract) - set(result) - {"description", "required_files", "required_paths"})
        if candidates:
            warn(f"Possible missing keys (verify against task): {candidates}")
    warn("PARTIAL: checked explicit required keys/files only. Verify field meanings, alternatives and types.")
    return files


def lookup(doc, pointer):
    """RFC 6901 pointer, including array indices, dots and literal slash keys."""
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise ValueError(f"invalid field pointer {pointer!r}, e.g. /figures/0/svg")
    for token in pointer[1:].split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(doc, dict) and key in doc:
            doc = doc[key]
        elif isinstance(doc, list) and re.fullmatch(r"0|[1-9]\d*", key) and int(key) < len(doc):
            doc = doc[int(key)]
        else:
            raise KeyError(pointer)
    return doc


def explicit_rules(result, rules, error):
    """Add positive constraints from a human/agent reading of the actual task."""
    if not isinstance(rules, dict) or set(rules) - {"fields", "files", "pairs"}:
        raise ValueError("rules must be an object with fields, files and/or pairs")
    fields, files, pairs = (rules.get(key, default) for key, default in
                            (("fields", {}), ("files", []), ("pairs", [])))
    def paths(seq):
        return isinstance(seq, list) and all(isinstance(s, str) and s.strip() for s in seq)

    if not isinstance(fields, dict) or not paths(files) or not isinstance(pairs, list):
        raise ValueError("expected fields object, files array and pairs array")
    if not (fields or files or pairs):
        raise ValueError("empty explicit rules")
    required = list(files)
    for pair in pairs:
        if not (paths(pair) and len(pair) == 2 and pair[0].lower().endswith(".svg")
                and pair[1].lower().endswith(".png")):
            raise ValueError(f"expected [svg filename, png filename], got {pair!r}")
        required.extend(pair)
    for pointer, rule in fields.items():
        if (not isinstance(rule, dict) or not rule
                or set(rule) - {"type", "length", "equals", "file"}):
            raise ValueError(f"{pointer}: specify type, length, equals or file")
        try:
            value = lookup(result, pointer)
        except KeyError:
            error(f"missing result field {pointer}")
            continue
        if "type" in rule:
            if rule["type"] not in ("array", "object", "string", "integer", "number", "boolean", "null"):
                raise ValueError(f"{pointer}: unsupported type")
            subset(value, {"type": rule["type"]}, pointer, error)
        if "length" in rule:
            count = rule["length"]
            if type(count) is not int or count < 0:
                raise ValueError(f"{pointer}: length must be a nonnegative integer")
            if not isinstance(value, (list, str, dict)) or len(value) != count:
                error(f"{pointer}: expected length {count}")
        if "equals" in rule and json.dumps(value, sort_keys=True) != json.dumps(rule["equals"], sort_keys=True):
            error(f"{pointer}: value differs from task")
        if "file" in rule:
            allowed = rule["file"]
            if isinstance(allowed, str):
                allowed = [allowed]
            if allowed is not True and not (paths(allowed) and allowed):
                raise ValueError(f"{pointer}: file needs true, a filename or allowed names")
            if not isinstance(value, str) or not value.strip():
                error(f"{pointer}: expected one file path")
            elif allowed is not True and value not in allowed:
                error(f"{pointer}: wrong file {value!r}, expected one of {allowed!r}")
            else:
                required.append(value)
    print(f"Explicit checks: {len(fields)} fields, {len(files)} files, {len(pairs)} SVG/PNG pairs")
    return required


def local_file(root, name, parent=None):
    path = Path(name)
    if name.replace("\\", "/").startswith("//"):
        raise ValueError("network path not allowed")
    if not path.is_absolute() and PureWindowsPath(name).anchor:
        raise ValueError("foreign absolute path")
    if path.is_absolute() and root not in path.parents:
        raise ValueError("outside output directory")
    path = ((parent or root) / path).resolve()
    if root not in path.parents:
        raise ValueError("outside output directory")
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("missing or empty file")
    return path


def embedded(ref, is_image, warn):
    head, sep, body = ref.partition(",")
    if not sep:
        raise ValueError("malformed data URI")
    fmt, *params = head[5:].lower().split(";")
    payload = unquote_to_bytes(body.split("#", 1)[0])
    if "base64" in params:
        payload = base64.b64decode(b"".join(payload.split()), validate=True)
    if not payload:
        raise ValueError("empty data URI")
    if not fmt.startswith("image/") and not is_image:
        return
    if fmt == "image/svg+xml":
        svg = ET.fromstring(payload)
        if svg.tag.split("}")[-1] != "svg" or not len(svg):
            raise ValueError("empty or malformed embedded SVG")
        warn("embedded SVG image: check editability and internal resources separately")
        return
    formats = {"image/png": ("PNG", b"\x89PNG\r\n\x1a\n"), "image/jpeg": ("JPEG", b"\xff\xd8"),
               "image/jpg": ("JPEG", b"\xff\xd8"), "image/gif": ("GIF", b"GIF8"),
               "image/webp": ("WEBP", b"RIFF")}
    if fmt not in formats and fmt.startswith("image/"):
        warn(f"{fmt}: embedded image format not verified")
        return
    matches = {name for name, magic in formats.values() if payload.startswith(magic)}
    if not matches or (fmt in formats and formats[fmt][0] not in matches):
        raise ValueError("bad embedded image header or media type")
    if "PNG" in matches and not payload.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
        raise ValueError("truncated embedded PNG")
    if Image is not None:
        with Image.open(BytesIO(payload), formats=list(matches)) as im:
            im.verify()
        with Image.open(BytesIO(payload), formats=list(matches)) as im:
            im.load()
    else:
        warn("no Pillow: embedded image header only")


def drawable(node, ids, stack=()):
    """Reject structurally empty art. Actual ink, masks and occlusion need a renderer."""
    tag = node.tag.split("}")[-1]
    style = node.get("style", "")
    if tag in ("defs", "mask", "clipPath", "marker", "pattern", "metadata", "title", "desc"):
        return False
    if node.get("display") == "none" or re.search(r"\bdisplay\s*:\s*none\b", style):
        return False
    if tag == "symbol" and not stack:
        return False
    if tag in ("image", "use"):
        ref = next((v.strip() for k, v in node.items() if k.split("}")[-1] == "href"), "")
        if tag == "use" and ref.startswith("#"):
            target = unquote(ref[1:])
            return (target in ids and target not in stack and
                    drawable(ids[target], ids, stack + (target,)))
        return bool(ref)
    if tag == "path":
        d = node.get("d", "").strip()
        return bool(re.search(r"[lLhHvVcCsSqQtTaA]", d) or
                    (d.startswith(("M", "m")) and len(re.findall(r"-?\d*\.?\d+(?:[eE][+-]?\d+)?", d)) >= 4)
                    or re.search(r"\bd\s*:\s*path\(", style))
    if tag == "text":
        return bool("".join(node.itertext()).strip())
    if tag in ("circle", "rect", "ellipse", "line", "polygon", "polyline", "foreignObject"):
        return True
    return any(drawable(child, ids, stack) for child in node)


def check_svg(path, root, error, warn):
    doc = ET.parse(path).getroot()
    if doc.tag.split("}")[-1] != "svg":
        raise ValueError("not an SVG document")
    ids = {n.get("id"): n for n in doc.iter() if n.get("id")}
    if len(ids) != sum(bool(n.get("id")) for n in doc.iter()):
        error(f"{path.name}: duplicate SVG ids")
    tags, refs, images = [], set(), set()
    for node in doc.iter():
        tag = node.tag.split("}")[-1]
        tags.append(tag)
        if tag in ("image", "use") and not any(k.split("}")[-1] == "href" and v.strip() for k, v in node.items()):
            error(f"{path.name}: {tag} without href")
        for key, val in node.items():
            if key.split("}")[-1] == "href" and tag != "a":
                refs.add(val.strip())
                if tag in ("image", "feImage"):
                    images.add(val.strip())
        css = " ".join(node.attrib.values()) + (" " + (node.text or "") if tag == "style" else "")
        refs.update(re.findall(r"""url\(\s*['"]?([^)'"]+)['"]?\s*\)""", css, re.I))
    if not drawable(doc, ids):
        if any(re.search(r"\bd\s*:\s*path\(", n.text or "") for n in doc.iter()
               if n.tag.split("}")[-1] == "style"):
            warn(f"{path.name}: CSS geometry needs rendering")
        else:
            error(f"{path.name}: no drawable SVG content")
    if "image" in tags and not set(tags) & {"path", "line", "circle", "ellipse", "polyline", "polygon", "use"}:
        warn(f"{path.name}: possibly a raster wrapper. Check object editability and labels.")
    for ref in sorted(refs):
        if ref.lower().startswith("data:"):
            try:
                embedded(ref, ref in images, warn)
            except (ValueError, OSError, SyntaxError, ET.ParseError, struct.error) as exc:
                error(f"{path.name}: invalid embedded data ({exc})")
            continue
        uri = urlsplit(ref.strip())
        if uri.scheme or uri.netloc:
            warn(f"{path.name}: external dependency not fetched. Verify portability.")
        elif uri.path:
            try:
                local_file(root, unquote(uri.path), path.parent)
            except (ValueError, OSError, RuntimeError) as exc:
                error(f"{path.name}: dependency {uri.path}: {exc}")
        elif unquote(uri.fragment) not in ids:
            error(f"{path.name}: unresolved internal reference {ref!r}")


def raster(path, size, previews):
    png = path.suffix.lower() == ".png"
    if Image is None:
        if not png:
            return
        with path.open("rb") as stream:
            if stream.read(16) != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
                raise ValueError("invalid PNG header")
            dims = struct.unpack(">II", stream.read(8))
            stream.seek(-12, 2)
            if not all(dims) or stream.read(12) != b"\0\0\0\0IEND\xaeB\x60\x82":
                raise ValueError("invalid PNG dimensions or missing final IEND")
    else:
        with Image.open(path) as im:
            if png and im.format != "PNG":
                raise ValueError("expected PNG")
            im.verify()
        with Image.open(path) as im:
            im.load()
            dims = im.size
            if previews is not None:
                im.thumbnail((476, 268))
                previews.append((path, im.convert("RGBA")))
    if png and size and dims != tuple(size):
        raise ValueError(f"PNG dimensions {dims}, expected {tuple(size)}")
    print(f"{path.name}: {dims[0]} x {dims[1]}")


def contact_sheet(dest, previews, root):
    dest = dest.resolve()
    if root in dest.parents or dest.suffix.lower() != ".png":
        raise ValueError("--sheet needs a PNG path outside --out")
    cols = min(len(previews), 2)
    sheet = Image.new("RGB", (cols * 500, math.ceil(len(previews) / cols) * 300), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (path, tile) in enumerate(previews):
        x, y = 500 * (i % cols), 300 * (i // cols)
        sheet.paste(tile, (x + (500 - tile.width) // 2, y + 24 + (268 - tile.height) // 2), tile)
        draw.text((x + 8, y + 5), str(i + 1), fill="black")
        print(f"Sheet [{i + 1}] {path.relative_to(root)}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expect", action="extend", nargs="+", default=[], metavar="FILE",
                        help="explicit required paths relative to --out, repeatable")
    parser.add_argument("--size", type=int, nargs=2, metavar=("W", "H"),
                        help="dimensions for expected PNGs, or inferred PNGs if no --expect")
    parser.add_argument("--sheet", type=Path, help="write PNG contact sheet outside --out")
    parser.add_argument("--rules", type=Path, help="work JSON with result fields, files and SVG/PNG pairs")
    args = parser.parse_args()
    root = args.out.resolve()
    errors, warnings = [], []
    case = read_json(args.case)
    result = read_json(local_file(root, "result.json"))
    if not isinstance(case, dict) or not isinstance(result, dict):
        raise ValueError("case.json and result.json must be objects")
    if (case.get("case_id") in (None, "") or type(case["case_id"]) is not type(result.get("case_id"))
            or case["case_id"] != result["case_id"]):
        errors.append("case_id missing or mismatched")
    required = contract_check(result, case.get("output_contract"), errors.append, warnings.append)
    if args.rules:
        required.extend(explicit_rules(result, read_json(args.rules), errors.append))
    # Only explicit paths are unambiguous. Results may also contain source names.
    guesses = [s for s in walk(result) if isinstance(s, str) and
               re.fullmatch(r"[^\r\n<>]+\.(?:svg|png|jpe?g|webp|tiff?|pdf|json|ya?ml|csv|tsv|toml)", s, re.I)]
    if not args.expect and not required:
        warnings.append("Supply --expect or --rules to verify the complete required file list, including omissions.")
    previews = [] if args.sheet else None
    seen = set()
    if Image is None:
        warnings.append("PARTIAL: no Pillow. PNG header and end only, no decoding or contact sheet.")
    for name in dict.fromkeys(args.expect + required + guesses):
        explicit = name in args.expect or name in required
        found = False
        try:
            path = local_file(root, name)
            found = True
            if path in seen:
                continue
            seen.add(path)
            suffix = path.suffix.lower()
            if suffix == ".svg":
                check_svg(path, root, errors.append, warnings.append)
            elif suffix == ".json":
                read_json(path)
            elif suffix in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"):
                size = args.size if name in args.expect or not args.expect else None
                raster(path, size, previews)
        except (OSError, ValueError, RuntimeError, ET.ParseError, struct.error, SyntaxError) as exc:
            (errors if explicit or found else warnings).append(f"{name}: {exc}")
    if args.sheet and previews:
        contact_sheet(args.sheet, previews, root)
    elif args.sheet:
        warnings.append("Sheet not generated: no decoded raster previews.")
    for level, issues in (("ERROR", errors), ("WARN", warnings)):
        for issue in issues:
            print(f"{level}: {issue}")
    print(f"{len(errors)} errors, {len(warnings)} warnings. Inspect actual figures and scientific content separately.")
    return int(bool(errors))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, RuntimeError, ET.ParseError) as exc:
        print(f"ERROR: {exc}")
        raise SystemExit(1)
