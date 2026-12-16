"""Inspect G04 metadata, verify mounted inputs, or check the final path contract."""
import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON key")
    return obj


def reject(value):
    raise ValueError("Not a JSON number: " + value)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=unique, parse_constant=reject)


def local(root, name):
    require(isinstance(name, str) and name and "\\" not in name and ":" not in name
            and all(p not in {"", ".", ".."} for p in name.split("/")), f"Unsafe path {name!r}")
    p = root.resolve(strict=True)
    for part in name.split("/"):
        p = p / part
        require(not p.is_symlink(), f"Link at {p}")
    require(p.is_file() and p.stat().st_size, f"Missing or empty {p}")
    return p


def inspect(case):
    require(isinstance(case, dict) and isinstance(case.get("case_id"), str)
            and case["case_id"].strip(), "Missing case_id")
    specs = case.get("output_contract")
    require(isinstance(specs, dict) and specs, "Expected an output_contract field map")
    required = {}
    for k, s in specs.items():
        require(isinstance(s, dict) and type(s.get("required", True)) is bool,
                f"Unsupported contract for {k}. Read task instructions.")
        if s.get("required", True):
            required[k] = s
    return dict(case_id=case["case_id"], task=case.get("task_file"),
                inputs=[f["path"] for f in case.get("input_files", [])],
                output_root=case.get("output_root"), required=required)


def inputs(case, root):
    entries = case.get("input_files")
    require(isinstance(entries, list) and entries, "No input_files")
    checked = []
    for entry in entries:
        name = entry["path"]
        if name.startswith("/input/"):
            name = name[len("/input/"):]
        p = local(root, name)
        if "bytes" in entry:
            require(type(entry["bytes"]) is int and p.stat().st_size == entry["bytes"],
                    f"Size mismatch: {name}")
        if "sha256" in entry:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            require(digest == entry["sha256"].lower(), f"SHA256 mismatch: {name}")
        checked.append(name)
    return checked


def png(p):
    try:
        from PIL import Image
    except ImportError:
        with p.open("rb") as f:
            head = f.read(24)
        require(head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR" and len(head) == 24,
                f"Bad PNG header: {p}")
        return {"decode": "unverified, header only. Open with a viewer before delivery."}
    with Image.open(p) as im:
        require(im.format == "PNG" and getattr(im, "n_frames", 1) == 1, f"Not a single PNG: {p}")
        im.verify()
    with Image.open(p) as im:
        im.load()
        require(im.convert("RGBA").getchannel("A").getbbox() is not None, "Fully transparent PNG")
        return {"decode": "complete", "size": list(im.size)}


def outputs(case, root):
    metadata = local(root, "result.json")
    used = [metadata]
    result = read(metadata)
    require(isinstance(result, dict) and result.get("case_id") == case["case_id"], "Wrong case_id")
    files = {}
    for key, spec in case["output_contract"].items():
        if key not in result and not spec.get("required", True):
            continue
        require(key in result, "Missing result field: " + key)
        value = result[key]
        require("value" not in spec or value == spec["value"], f"{key}: expected {spec.get('value')!r}")
        kind = spec.get("type")
        if kind != "path":
            types = {"string": (str,), "number": (int, float), "boolean": (bool,),
                     "integer": (int,), "array": (list,), "object": (dict,)}
            require(kind in types and type(value) in types[kind], f"Unsupported or wrong type: {key}")
            continue
        require(isinstance(value, str), "Expected path string: " + key)
        name = value
        if value.startswith("/"):
            name = str(PurePosixPath(value).relative_to(case.get("output_root", "/app/output")))
        require(name != "result.json" and name not in files, f"Reused output {name}")
        p = local(root, name)
        require(not any(p.samefile(other) for other in used), f"Duplicate file reference: {name}")
        used.append(p)
        files[name] = {"bytes": p.stat().st_size}
        if p.suffix.lower() == ".png":
            files[name].update(png(p))
        if p.suffix.lower() == ".json":
            data = read(p)
            require(isinstance(data, (list, dict)) and data, f"Empty or invalid report: {name}")
            if isinstance(data, dict) and "case_id" in data:
                require(data["case_id"] == case["case_id"], f"Wrong case_id in {name}")
            if isinstance(data, dict) and "ready" in data and data["ready"] is not True:
                files[name]["warning"] = "Report has unresolved checks or an unrecognized ready flag"
    extras = sorted(str(p.relative_to(root)) for p in root.rglob("*")
                    if p.is_file() and p.relative_to(root).as_posix() not in {*files, "result.json"})
    return dict(files=files, unreferenced_files=extras, scope="Structure only; verify image and task-specific report")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", type=Path)
    cli.add_argument("--inputs", type=Path, help="Check mounted /input files")
    cli.add_argument("--outputs", type=Path, help="Check result.json and referenced files")
    args = cli.parse_args()
    try:
        data = read(args.case)
        report = inspect(data)
        if args.inputs:
            report["checked_inputs"] = inputs(data, args.inputs)
        if args.outputs:
            report["checked_outputs"] = outputs(data, args.outputs)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError, AttributeError, SyntaxError) as error:
        print(json.dumps(dict(error=str(error))))
        sys.exit(1)
