"""Inspect the original contract and commit an answer only after read-back checks."""
import argparse
import re
import shutil
import sys
from pathlib import Path

from common import database, encode, pointer, read, schema, sha, write
from delivery import (as_pointer, check_target, evidence_paths, file_hash, local,
                      required_files, resolve)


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

def schema_for(spec):
    if not isinstance(spec, dict):
        return {}
    for key in ("result.json", "result_json", "json_schema", "schema"):
        if isinstance(spec.get(key), dict):
            return schema_for(spec[key])
    return spec if "properties" in spec or spec.get("type") == "object" else {}


def review(answer, case, names):
    issues = []
    if answer.get("case_id") != case["case_id"] or type(answer.get("case_id")) != type(case["case_id"]):
        issues.append("case_id mismatch")
    spec = schema_for(case["output_contract"])
    for k in names:
        field = spec.get("properties", {}).get(k)
        if k not in answer:
            issues.append("missing " + k)
        elif (field is None and answer[k] is None) or isinstance(answer[k], str) and not answer[k].strip():
            issues.append("check null or blank " + k)
    if spec:
        try:
            import jsonschema
            if re.search(r'"\$(?:ref|dynamicRef|recursiveRef)"\s*:\s*"(?!#)', encode(spec)):
                issues.append("external schema reference: validate offline")
            else:
                validator = jsonschema.validators.validator_for(spec)
                validator.check_schema(spec)
                for err in validator(spec).iter_errors(answer):
                    issues.append(f"{list(err.path)} {err.message[:180]}")
        except Exception as exc:
            issues.append(f"schema check unavailable: {str(exc)[:180]}")
    if not names:
        issues.append("unstructured contract: inspect original manually or pass --fields")
    return issues


def initialize(case, out, names=None):
    target = out / "result.json"
    if target.exists():
        old = read(target)
        if (old.get("case_id") != case["case_id"] or (out / "delivery_manifest.json").exists()
                or any(v is not None for k, v in old.items() if k not in ("case_id", "status"))
                or old.get("status") not in ("partial", None)):
            raise ValueError("existing answer: use a fresh output directory")
        return
    names = names or contract(case["output_contract"])
    draft = dict.fromkeys(names)
    draft["case_id"] = case["case_id"]
    if "status" in names:
        draft["status"] = "partial"
    write(out / "delivery_check.json", {"stage": "partial", "issues": ["analysis pending"]})
    write(target, draft)


def scan(case_path, out, names):
    case = read(case_path)
    initialize(case, out, names)
    files = discover(case_path.parent)
    fields = {k: None for k in names if k != "case_id"}
    if "status" in fields:
        fields["status"] = {"$from": "/status"}
    draft = {"case_id": case["case_id"], "case": str(case_path.resolve()),
             "sources": [], "columns": {}, "rules": [], "summaries": [],
             "delivery": {"bindings": fields, "targets": {}}}
    for key in ("task", "dictionary"):
        if key + ".md" in files:
            draft[key] = str((case_path.parent / (key + ".md")).resolve())
    return {"case_id": case["case_id"], "case_keys": list(case), "files": files,
            "output_contract": case["output_contract"], "detected_fields": names,
            "required_files": required_files(case["output_contract"]),
            "plan_draft": draft, "review": "Inspect original task, field meanings, nested keys, file names and allowed statuses."}


def finalize(case_path, out, *, answers=None, check=False, fields=None):
    case = read(case_path)
    spec = case["output_contract"]
    names = fields if fields is not None else contract(spec)
    if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
        raise ValueError("fields must be an array of strings")
    run = read(out / "run.json")
    plan = read(out / "plan.json")
    cfg = plan.get("delivery", {})
    issues, hashes, checked = [], {}, []
    target = out / "result.json"
    seal = out / "delivery_manifest.json"
    stored = read(seal) if seal.exists() else {}
    from verify import verify

    audit = verify(out)
    issues.extend("analysis: " + msg for msg in audit["issues"])
    if run.get("case_id") != case["case_id"]:
        issues.append("analysis belongs to another case")
    if run.get("documents", {}).get("case", {}).get("sha256", sha(case_path)) != sha(case_path):
        issues.append("case changed since analysis")
    if set(cfg) - {"bindings", "targets", "required_files", "file_map", "evidence_fields", "fields"}:
        issues.append("unknown delivery options: check plan")
    if fields is None and cfg.get("fields") is not None:
        names = cfg["fields"]
    if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
        raise ValueError("invalid fields")
    if check:
        bindings = read(out / "bindings.json")
    elif answers is not None:
        bindings = answers
    else:
        bindings = cfg.get("bindings", {})
    try:
        expected = resolve(bindings, run, out)
        expected.setdefault("case_id", case["case_id"])
    except Exception as exc:
        issues.append(f"binding: {exc}")
        expected = {"case_id": case["case_id"]}
    draft = read(target) if check else expected
    if check and draft != expected:
        issues.append("result differs from the saved bindings")
    issues.extend(review(draft, case, names))
    partial = run.get("status") == "partial" and draft.get("status") in ("partial", "incomplete")
    if run.get("status") != "ok" and not partial:
        issues.append("analysis incomplete: cannot publish success; use a partial status and explain exclusions")
    for path, rule in cfg.get("targets", {}).items():
        try:
            check_target(rule, pointer(draft, as_pointer(path)), plan, run, out)
            checked.append(path)
        except Exception as exc:
            issues.append(f"target {path}: {exc}")
    required = required_files(spec) + list(cfg.get("required_files", []))
    file_map = cfg.get("file_map", {})
    required.extend(file_map)
    try:
        required.extend(evidence_paths(draft, cfg))
    except Exception as exc:
        issues.append(f"evidence: {exc}")
    current = read(out / "manifest.json")["files"]
    for rel in dict.fromkeys(required):
        if rel in ("result.json", "./result.json"):
            continue
        try:
            dst = local(out, rel)
            if rel in file_map:
                src = file_map[rel]
                if src not in current or file_hash(out, src) != current[src]:
                    raise ValueError("source is not verified in the current run")
                if not check and not issues and not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(local(out, src), dst)
                if not dst.is_file() or sha(dst) != current[src]:
                    raise ValueError("destination missing or inconsistent with mapped source")
            digest = file_hash(out, rel)
            if rel not in current and rel not in file_map:
                if rel not in cfg.get("required_files", []):
                    raise ValueError("untracked file: explicitly register the supplement under delivery.required_files")
            hashes[rel] = digest
        except Exception as exc:
            issues.append(f"file {rel}: {exc}")
    if check:
        if not stored:
            issues.append("missing delivery manifest")
        else:
            if stored.get("case_sha256") != sha(case_path) or stored.get("result_sha256") != sha(target):
                issues.append("case or result changed since publication")
            if stored.get("files") != hashes or stored.get("bindings_sha256") != sha(out / "bindings.json"):
                issues.append("evidence or bindings changed since publication")
            if stored.get("analysis_sha256") != sha(out / "manifest.json"):
                issues.append("analysis manifest changed since publication")
    elif not issues:
        write(out / "bindings.json", bindings)
        write(out / "candidate.json", draft)
        receipt = {"case_sha256": sha(case_path), "files": hashes,
                   "bindings_sha256": sha(out / "bindings.json"),
                   "analysis_sha256": sha(out / "manifest.json"),
                   "result_sha256": sha(out / "candidate.json")}
        if read(out / "candidate.json") != draft:
            raise ValueError("roundtrip mismatch")
        write(seal, receipt)
        (out / "candidate.json").replace(target)
        return finalize(case_path, out, check=True, fields=names)
    else:
        write(out / "candidate.json", draft)
    report = {"case_id": case["case_id"], "fields": names, "issues": issues,
              "stage": "needs_review" if issues else ("partial" if partial else "verified"),
              "targets_verified": checked, "checked_files": list(hashes),
              "scope": "Schema, analysis, declared targets and files only. Review scientific meaning and other fields separately."}
    write(out / "delivery_check.json", report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["scan", "finish", "check"])
    p.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p.add_argument("--out", type=Path, default=Path("/app/output"))
    p.add_argument("--answers", type=Path)
    p.add_argument("--fields", type=Path)
    p.add_argument("--draft", type=Path)
    a = p.parse_args()
    try:
        fields = read(a.fields) if a.fields else None
        if a.mode == "scan":
            info = scan(a.case, a.out, fields or contract(read(a.case)["output_contract"]))
            if a.draft:
                if a.draft.exists():
                    raise ValueError("draft exists: choose a new path")
                write(a.draft, info["plan_draft"])
            print(encode(info))
            return 0
        report = finalize(a.case, a.out, answers=read(a.answers) if a.answers else None,
                          check=a.mode == "check", fields=fields)
    except Exception as exc:
        report = {"issues": [f"{type(exc).__name__}: {exc}"], "stage": "needs_review"}
        if a.mode != "scan":
            write(a.out / "delivery_check.json", report)
    print(encode(report))
    return 2 if report["issues"] or report["stage"] != "verified" else 0


if __name__ == "__main__":
    sys.exit(main())
