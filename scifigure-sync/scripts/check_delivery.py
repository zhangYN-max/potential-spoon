#!/usr/bin/env python3
"""Offline preflight. Check the actual result; never generate or repair it."""

import argparse
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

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
        warn("PARTIAL: no structured output_contract. Read case/task and supply --expect.")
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


def check_svg(path, root, error, warn):
    doc = ET.parse(path).getroot()
    if doc.tag.split("}")[-1] != "svg":
        raise ValueError("not an SVG document")
    ids = {n.get("id") for n in doc.iter() if n.get("id")}
    tags, refs = [], set()
    for node in doc.iter():
        tag = node.tag.split("}")[-1]
        tags.append(tag)
        if tag in ("image", "use") and not any(k.split("}")[-1] == "href" for k in node.keys()):
            warn(f"{path.name}: {tag} without href. Verify rendering.")
        for key, val in node.items():
            if key.split("}")[-1] == "href" and tag != "a":
                refs.add(val.strip())
        css = " ".join(node.attrib.values()) + (" " + (node.text or "") if tag == "style" else "")
        refs.update(re.findall(r"""url\(\s*['"]?([^)'"]+)['"]?\s*\)""", css, re.I))
    if "image" in tags and not set(tags) & {"path", "line", "circle", "ellipse", "polyline", "polygon", "use"}:
        warn(f"{path.name}: possibly a raster wrapper. Check object editability and labels.")
    for ref in sorted(refs):
        if ref.lower().startswith("data:"):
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
    # Only explicit paths are unambiguous. Results may also contain source names.
    guesses = [s for s in walk(result) if isinstance(s, str) and
               re.fullmatch(r"[^\r\n<>]+\.(?:svg|png|jpe?g|webp|tiff?|pdf|json|ya?ml|csv|tsv|toml)", s, re.I)]
    if not args.expect:
        warnings.append("Supply --expect to verify the complete required file list, including omissions.")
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
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR: {exc}")
        raise SystemExit(1)
