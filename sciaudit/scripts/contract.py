"""Discover actual input and map computed evidence to the caller's field names."""

import argparse
import re
import sys
from pathlib import Path

from common import database, encode, pointer, read, schema, sha, write


def keys(spec):
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, dict):
        return list(spec)
    if not isinstance(spec, list):
        return []
    names = []
    for item in spec:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            val = next((item[k] for k in ("name", "field", "key", "id", "path") if k in item), None)
            names.extend([val] if val else list(item))
    return list(dict.fromkeys(n for n in names if isinstance(n, str)))


def contract(spec):
    if isinstance(spec, dict):
        for k in ("result.json", "result_json", "json_schema", "schema"):
            if isinstance(spec.get(k), dict):
                return contract(spec[k])
        fields = []
        for k in (
            "properties",
            "required",
            "required_fields",
            "fields",
            "required_keys",
            "output_fields",
            "required_result_fields",
            "result_fields",
        ):
            if isinstance(spec.get(k), (dict, list)):
                fields.extend(keys(spec[k]))
        if fields:
            return list(dict.fromkeys(fields))
        if "type" in spec and spec["type"] == "object":
            return []
    if isinstance(spec, str):
        return []
    return keys(spec)


def discover(folder):
    files = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        info = files[path.relative_to(folder).as_posix()] = {"bytes": path.stat().st_size}
        try:
            with path.open("rb") as f:
                head = f.read(1000)
            if head.startswith(b"SQLite format 3\0"):
                with database(path) as db:
                    info["tables"] = schema(db)
            elif path.suffix.lower() in {".csv", ".data", ".tsv", ".txt"}:
                info["first_record"] = head.decode("utf-8-sig", "replace").splitlines()[:1]
        except Exception as exc:
            info["error"] = str(exc)
    return files


def resolve(x, data):
    if isinstance(x, list):
        return [resolve(v, data) for v in x]
    if isinstance(x, dict):
        if list(x) == ["$from"]:
            return pointer(data, x["$from"])
        return {k: resolve(v, data) for k, v in x.items()}
    return x


def review(answer, case, names):
    issues = []
    if answer.get("case_id") != case["case_id"]:
        issues.append("case_id mismatch")
    for k in names:
        if k not in answer:
            issues.append("missing " + k)
        elif answer[k] is None or isinstance(answer[k], str) and not answer[k].strip():
            issues.append("check null or blank " + k)
    spec = case["output_contract"]
    if isinstance(spec, dict):
        for k in ("result.json", "result_json", "json_schema", "schema"):
            if isinstance(spec.get(k), dict):
                spec = spec[k]
        if isinstance(spec.get("properties"), dict):
            try:
                import jsonschema

                if re.search(r'"\$(?:ref|dynamicRef)"\s*:\s*"(?!#)', encode(spec)):
                    issues.append("external schema reference: validate offline")
                else:
                    validator = jsonschema.validators.validator_for(spec)
                    validator.check_schema(spec)
                    for err in validator(spec).iter_errors(answer):
                        issues.append(f"{list(err.path)} {err.message[:200]}")
            except Exception as exc:
                issues.append(f"schema check unavailable: {str(exc)[:180]}")
    if not names:
        issues.append("unstructured contract: inspect original manually or pass --fields")
    return issues


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["scan", "finish", "check"])
    p.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p.add_argument("--out", type=Path, default=Path("/app/output"))
    p.add_argument(
        "--answers",
        type=Path,
        help="JSON of case fields. Use {$from: /pointer} for run.json values",
    )
    p.add_argument(
        "--fields", type=Path, help="verified JSON list for ambiguous natural-language contracts"
    )
    a = p.parse_args()
    case = read(a.case)
    spec = case["output_contract"]
    names = read(a.fields) if a.fields else contract(spec)
    if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
        raise ValueError("fields must be an array of strings")
    target = a.out / "result.json"
    if a.mode == "scan":
        print(
            encode(
                {
                    "case_id": case["case_id"],
                    "case_keys": list(case),
                    "output_contract": spec,
                    "detected_fields": names,
                    "files": discover(a.case.parent),
                }
            )
        )
        if not target.exists():
            write(target, {**dict.fromkeys(names), "case_id": case["case_id"], "status": "partial"})
        return
    runfile = a.out / "run.json"
    run = read(runfile) if runfile.is_file() else {}
    if a.mode == "finish":
        if not a.answers:
            p.error("finish requires --answers")
        draft = resolve(read(a.answers), run)
        draft.setdefault("case_id", case["case_id"])
    else:
        draft = read(target)
    issues = review(draft, case, names)
    if a.mode == "check" and (a.out / "bindings.json").is_file():
        expected = resolve(read(a.out / "bindings.json"), run)
        expected.setdefault("case_id", case["case_id"])
        if expected != draft:
            issues.append("result differs from the saved bindings and computed values")
    if run:
        if run.get("case_id") != case["case_id"]:
            issues.append("analysis belongs to another case")
        if run.get("status") != "ok" and str(draft.get("status")).lower() in (
            "ok",
            "success",
            "complete",
            "completed",
            "passed",
        ):
            issues.append(
                "analysis incomplete: reconcile actual limitations before claiming success"
            )
    report = {
        "case_id": case["case_id"],
        "case_sha256": sha(a.case),
        "fields": names,
        "issues": issues,
        "scope": "key/identity/schema checks only; review scientific content",
    }
    if a.mode == "finish":
        if issues:
            write(a.out / "candidate.json", draft)
        else:
            write(target, draft)
            write(a.out / "bindings.json", read(a.answers))
    if target.exists():
        report["result_sha256"] = sha(target)
    write(a.out / "delivery_check.json", report)
    print(encode(report))
    return 2 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
