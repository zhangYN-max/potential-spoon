"""Offline case inventory, explicit field binding and delivery checks. Standard library first."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def plain(obj):
    if isinstance(obj, dict):
        return {str(k): plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [plain(v) for v in obj]
    if hasattr(obj, "item"):
        return plain(obj.item())
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(plain(obj), ensure_ascii=False, allow_nan=False, indent=2)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data + "\n", encoding="utf-8")
    tmp.replace(path)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for buf in iter(lambda: f.read(1 << 18), b""):
            h.update(buf)
    return h.hexdigest()


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def inspect_file(p):
    info = {"bytes": p.stat().st_size, "sha256": sha(p)}
    ext = p.suffix.lower()
    with p.open("rb") as f:
        sqlite = f.read(16) == b"SQLite format 3\x00"
    if sqlite:
        db = connect(p)
        try:
            info["tables"] = {}
            for name, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"):
                t = quote(name)
                info["tables"][name] = {"schema": sql, "rows": db.execute("SELECT count(*) FROM " + t).fetchone()[0],
                                        "preview": [list(map(str, row)) for row in db.execute("SELECT * FROM " + t + " LIMIT 2")]}
        finally:
            db.close()
    elif ext in (".csv", ".tsv"):
        with p.open(encoding="utf-8-sig", newline="") as f:
            records = csv.reader(f, delimiter="\t" if ext == ".tsv" else ",")
            info["header"] = next(records, [])
            info["preview"] = [next(records, []) for _ in range(2)]
    elif ext == ".json":
        obj = read(p)
        info["keys_or_length"] = list(obj)[:80] if isinstance(obj, dict) else len(obj) if isinstance(obj, list) else type(obj).__name__
    return info


def fields(contract):
    if isinstance(contract, dict):
        if "properties" in contract and isinstance(contract["properties"], dict):
            return list(dict.fromkeys([*contract.get("required", []), *contract["properties"]]))
        for k in ("required_fields", "fields", "required_keys", "required", "result_fields", "result_json"):
            if isinstance(contract.get(k), (dict, list)):
                return fields(contract[k])
        return list(contract)
    if isinstance(contract, list):
        return [v for item in contract if (v := item if isinstance(item, str) else
                next((item[k] for k in ("name", "key", "field") if k in item), None)
                if isinstance(item, dict) else None) and isinstance(v, str)]
    return []


def inspect_case(path):
    j = read(path)
    inventory = {}
    for p in sorted(path.parent.rglob("*")):
        if p.is_file() and not p.is_symlink():
            try:
                inventory[str(p.relative_to(path.parent))] = inspect_file(p)
            except Exception as e:
                inventory[str(p)] = {"error": str(e)}
    contract = j.get("output_contract")
    return {"case_id": j.get("case_id"), "input_files": inventory,
            "output_contract": contract, "candidate_fields_review_against_task": fields(contract)}


def pointer(obj, key):
    if key == "":
        return obj
    if not key.startswith("/"):
        raise ValueError("Use an RFC6901 JSON pointer beginning with /")
    for part in key[1:].split("/"):
        k = part.replace("~1", "/").replace("~0", "~")
        obj = obj[int(k)] if isinstance(obj, list) else obj[k]
    return obj


def local(out, name):
    p = (out / name).resolve()
    if not p.is_relative_to(out.resolve()) or not p.is_file() or p.stat().st_size == 0:
        raise ValueError(f"Missing, empty or external artifact: {name}")
    return p


def resolve(value, out):
    if isinstance(value, dict):
        if set(value) == {"$from"}:
            name, _, key = value["$from"].partition("#")
            path = local(out, name)
            return pointer(read(path), key) if path.suffix == ".json" else path.read_text(encoding="utf-8")
        if set(value) == {"$path"}:
            return local(out, value["$path"]).relative_to(out.resolve()).as_posix()
        return {k: resolve(v, out) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, out) for v in value]
    return value


def finish(case, out, binding, keys=None, check=False):
    contract = case.get("output_contract")
    names = keys if keys is not None else fields(contract)
    issues = []
    if not names and contract:
        issues.append("Unparsed contract: read task and supply --keys")
    if case.get("case_id") in ("", None):
        issues.append("Missing case_id in input")
    result = read(out / "result.json") if check else resolve(binding, out)
    if not check:
        result["case_id"] = case.get("case_id")
    if result.get("case_id") != case.get("case_id"):
        issues.append("case_id mismatch")
    for name in names:
        if name not in result or result[name] in ("", None):
            issues.append("Missing or null; check applicability: " + name)
    if isinstance(contract, dict) and "properties" in contract:
        try:
            import jsonschema
            if '"$ref"' in json.dumps(contract):
                issues.append("Review schema references offline")
            else:
                jsonschema.validate(result, contract)
        except ImportError:
            issues.append("jsonschema unavailable: verify nested fields and types manually")
        except Exception as e:
            issues.append("Schema: " + str(e)[:600])
    checked = 0
    for manifest in sorted(out.rglob("analysis.json")):
        data = read(manifest)
        if not isinstance(data,dict) or not {"artifacts","figures","status"}.issubset(data):
            continue
        if data.get("case_id") is not None and data["case_id"] != case.get("case_id"):
            issues.append("Analysis case_id mismatch: "+manifest.relative_to(out).as_posix())
        if data["status"] in ("FAIL", "BLOCKED", "PARTIAL"):
            issues.append("Partial or failed analysis; explain or repair before finalizing")
        for f, digest in data.get("artifacts", {}).items():
            try:
                if sha(local(manifest.parent, f)) != digest:
                    issues.append("Artifact changed: " + (manifest.parent/f).relative_to(out).as_posix())
                checked += 1
            except ValueError as e:
                issues.append(str(e))
    for manifest in sorted(out.rglob("queries.json")):
        data = read(manifest)
        if not isinstance(data,dict) or not isinstance(data.get("queries"),dict):
            continue
        for key, item in data["queries"].items():
            if item.get("status") == "FAILED":
                issues.append("Review failed SQL: " + key)
            if "file" in item and "sha256" in item:
                try:
                    if sha(local(manifest.parent,item["file"])) != item["sha256"]:
                        issues.append("Query artifact changed: " + key)
                    checked += 1
                except ValueError as e:
                    issues.append(str(e))
    if not check:
        write(out / "result.json", result)
    report = {"case_id": case.get("case_id"), "keys_checked": names, "issues": issues, "files_hashed":checked,
              "check": "REVIEW" if issues else "STRUCTURE_OK",
              "scope": "Key coverage and registered file hashes only; read task for scientific completeness."}
    write(out / "contract_check.json", report)
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["inspect", "finish", "check"])
    ap.add_argument("--case", type=Path, default=Path("/input/case.json"))
    ap.add_argument("--out", type=Path, default=Path("/app/output"))
    ap.add_argument("--bind", type=Path)
    ap.add_argument("--keys", type=Path, help="JSON list of actual names for nonstandard contracts")
    a = ap.parse_args()
    if a.mode == "inspect":
        report = inspect_case(a.case)
    else:
        if a.mode == "finish" and not a.bind:
            ap.error("finish requires --bind")
        report = finish(read(a.case), a.out, read(a.bind) if a.bind else {},
                        read(a.keys) if a.keys else None, a.mode == "check")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(2 if report.get("issues") else 0)
