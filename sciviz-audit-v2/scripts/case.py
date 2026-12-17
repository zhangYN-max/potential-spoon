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
            return list(contract.get("required",contract["properties"]))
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


def numeric_bindings(out):
    """Only unambiguous summaries from one non-faceted comparison in its declared unit."""
    for prefix in ("viz/",""):
        path=out/(prefix+"analysis.json")
        if not path.is_file():
            continue
        doc=read(path)
        specfile=out/(prefix+"reproduce/spec.json")
        if len(doc.get("figures",{}))!=1 or not specfile.is_file():
            continue
        key,entry=next(iter(doc["figures"].items()))
        if entry.get("kind") not in ("box","bar","mean") or not entry.get("statistics"):
            continue
        spec=read(specfile)
        f=spec["figures"][0]
        if f.get("facet"):
            continue
        group=f.get("group")
        unit=f.get("yunit",spec.get("dictionary",{}).get(f.get("y"),{}).get("unit"))
        file=prefix+entry["statistics"]
        records=read(local(out,file))["A"]["groups"]
        def item(g,k):
            g=g.replace("~","~0").replace("/","~1")
            return {"$from":file+"#/A/groups/"+g+"/"+k}
        mappings={}
        if group:
            mappings["n_by_"+group]={g:item(g,"n") for g in records}
        for label,field in (("means","mean"),("medians","median")):
            mappings[label]={g:item(g,field) for g in records}
            if unit:
                mappings[label+"_"+str(unit)]=mappings[label]
        if all(r.get("lower") is not None for r in records.values()):
            interval={g:[item(g,"lower"),item(g,"upper")] for g in records}
            mappings["intervals"]=interval
            if unit:
                mappings["intervals_"+str(unit)]=interval
        return mappings
    return {}


def congruent(a,b):
    if isinstance(a,dict) and isinstance(b,dict):
        return set(a)==set(b) and all(congruent(a[k],b[k]) for k in a)
    if isinstance(a,list) and isinstance(b,list):
        return len(a)==len(b) and all(congruent(x,y) for x,y in zip(a,b))
    return type(a) in (float,int) and type(b) in (float,int) and math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-10)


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
    try:
        for k,b in numeric_bindings(out).items():
            if k in result and isinstance(result[k],dict) and set(result[k])==set(b) and not congruent(result[k],resolve(b,out)):
                issues.append("Group values differ from computed statistics, check rounding and units: "+k)
        for k in ("figure","figure_path","plot_path","report_path"):
            if isinstance(result.get(k),str) and Path(result[k]).suffix.lower() in (".svg",".pdf",".png",".tiff",".md"):
                local(out,result[k])
    except (ValueError,KeyError,OSError) as e:
        issues.append("Evidence resolution: "+str(e))
    for name in names:
        if name not in result or result[name] in ("", None, {}, []):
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
        if "inputs" in manifest.relative_to(out).parts:
            continue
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
        if "inputs" in manifest.relative_to(out).parts:
            continue
        data = read(manifest)
        if not isinstance(data,dict) or not isinstance(data.get("queries"),dict):
            continue
        for key, item in data["queries"].items():
            if item.get("status") != "OK":
                issues.append("Review SQL "+str(item.get("status"))+": " + key)
            if "file" in item and "sha256" in item:
                try:
                    if sha(local(manifest.parent,item["file"])) != item["sha256"]:
                        issues.append("Query artifact changed: " + key)
                    checked += 1
                except ValueError as e:
                    issues.append(str(e))
    if not check:
        write(out / "result.json", result)
        write(out / "binding.json",binding)
        write(out / "seal.json",{"files":{p.relative_to(out).as_posix():sha(p) for p in out.rglob("*")
                            if p.is_file() and p.relative_to(out).as_posix() not in ("seal.json","contract_check.json")}})
    else:
        try:
            expected=resolve(read(local(out,"binding.json")),out)
            expected["case_id"]=case.get("case_id")
            for k in sorted(set(expected)|set(result)):
                if k not in result or k not in expected or json.dumps(result[k],sort_keys=True)!=json.dumps(expected[k],sort_keys=True):
                    issues.append("Field differs from binding: "+k)
            for name,digest in read(local(out,"seal.json"))["files"].items():
                if sha(local(out,name))!=digest:
                    issues.append("Changed after binding: "+name)
                checked+=1
        except Exception as e:
            issues.append("Could not re-resolve delivery evidence: "+str(e))
    if (out/"review.json").is_file():
        issues+=read(out/"review.json").get("issues",[])
    report = {"case_id": case.get("case_id"), "keys_checked": names, "issues": list(dict.fromkeys(issues)), "files_hashed":checked,
              "check": "REVIEW" if issues else "STRUCTURE_OK",
              "scope": "Required keys, registered artifacts and binding consistency. Verify scientific interpretation separately."}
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
