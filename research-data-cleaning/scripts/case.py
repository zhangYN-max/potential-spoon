"""Inspect a case without assuming its schema. Check JSON shapes and declared paths."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from clean import unique_pairs, require


def reject(x):
    raise ValueError("non-finite constant " + x)


def read(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_pairs, parse_constant=reject)
    json.dumps(obj, allow_nan=False)
    return obj


def describe(v, level=0):
    if isinstance(v, dict):
        if level > 3:
            return list(v)[:20]
        return {k: describe(x, level+1) for k,x in list(v.items())[:30]}
    if isinstance(v, list):
        return {"count":len(v), "first":describe(v[0], level+1) if v else None}
    return str(v)[:150]


def inventory(root):
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root.resolve()):
            continue
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024*1024), b""):
                h.update(chunk)
        files[p.relative_to(root).as_posix()] = {"bytes":p.stat().st_size, "sha256":h.hexdigest()}
    return files


def declared(contract):
    """Identify schema keys, structured lists, and direct name-to-instruction maps."""
    if isinstance(contract, list):
        fields = [x if isinstance(x, str) else x.get("name", x.get("field")) if isinstance(x, dict)
                  else None for x in contract]
        return [x for x in fields if isinstance(x, str) and re.fullmatch(r"[\w.-]+",x)]
    if not isinstance(contract, dict):
        return []
    names = []
    for k in ("required", "required_fields", "fields", "result_fields", "required_keys", "output_fields"):
        if isinstance(contract.get(k), list):
            names.extend(declared(contract[k]))
        elif isinstance(contract.get(k), dict):
            names.extend(contract[k])
    if "properties" in contract and isinstance(contract["properties"], dict):
        names.extend(contract["properties"])
    if names:
        return sorted(set(names))
    if contract.get("type") == "object" or "$schema" in contract:
        return []
    return list(contract)


def shapes(schema, v, at, errors):
    if not isinstance(schema, dict):
        return
    types = {"object":dict, "array":list, "string":str, "integer":int, "number":(int,float),
             "boolean":bool, "null":type(None)}
    ts = schema.get("type")
    ts = ts if isinstance(ts, list) else [ts] if isinstance(ts, str) else []
    if ts and all(t in types for t in ts) and not any(isinstance(v,types[t]) and
             not (t in ("number","integer") and isinstance(v,bool)) for t in ts):
        errors.append(at+" type mismatch")
    if isinstance(schema.get("enum"), list) and v not in schema["enum"]:
        errors.append(at+" enum mismatch")
    if isinstance(v, dict):
        if schema.get("additionalProperties") is False:
            for k in set(v)-set(schema.get("properties",{})):
                errors.append(at+" unexpected "+k)
        if isinstance(schema.get("required"), list):
            for k in schema["required"]:
                if isinstance(k,str) and k not in v:
                    errors.append(at+" missing "+k)
        if isinstance(schema.get("properties"),dict):
            for f, s in schema["properties"].items():
                if f in v:
                    shapes(s,v[f],at+"."+f,errors)
    if isinstance(v,list):
        if len(v)<schema.get("minItems",0) or len(v)>schema.get("maxItems",len(v)):
            errors.append(at+" array length")
    if isinstance(v,str) and len(v)<schema.get("minLength",0):
        errors.append(at+" short string")
    if isinstance(v,(int,float)) and not isinstance(v,bool):
        if v < schema.get("minimum",v) or v > schema.get("maximum",v):
            errors.append(at+" numeric range")
    if isinstance(v,list) and "items" in schema:
        for i, x in enumerate(v):
            shapes(schema["items"],x,f"{at}[{i}]",errors)


def check(case, result, fields, artifacts):
    obj = read(result)
    require(isinstance(obj, dict), "result must be an object")
    require("case_id" in case and case["case_id"] is not None and obj.get("case_id") == case["case_id"]
            and type(obj.get("case_id")) is type(case["case_id"]), "case_id differs or is missing")
    schema = case.get("output_contract")
    names = sorted(set(declared(schema)) | set(fields or []))
    require(names, "No fields recognized. Read the contract, then provide explicit --fields")
    errors = ["missing field "+k for k in names if k not in obj]
    if isinstance(schema,dict) and isinstance(schema.get("properties"),dict):
        shapes(schema,obj,"$",errors)
    elif isinstance(schema,dict):
        for name in names:
            if name in obj:
                shapes(schema.get(name),obj[name],"$."+name,errors)
    for filename in artifacts:
        p = (result.parent/filename).resolve()
        if not p.is_relative_to(result.parent.resolve()) or not p.is_file() or not p.stat().st_size:
            errors.append("missing or empty artifact: "+filename)
    require(not errors, " | ".join(errors))
    return dict(check="structural only", case_id=obj["case_id"], checked_fields=names,
                actual_fields=list(obj), checked_artifacts=artifacts,
                caution="Read original contract manually for nesting, semantics, file references and completeness."
                        if names else "No contract fields recognized. Supply --fields from the actual contract.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["inspect","check"])
    p.add_argument("case", type=Path)
    p.add_argument("result", type=Path, nargs="?")
    p.add_argument("--fields", nargs="+")
    p.add_argument("--artifacts", nargs="+", default=[])
    args = p.parse_args()
    case = read(args.case)
    if args.mode == "inspect":
        return dict(case_id=case.get("case_id"), top_keys=list(case), output_contract=case.get("output_contract"),
                    contract_fields=declared(case.get("output_contract")),
                    preview={k:describe(v) for k,v in case.items() if k!="output_contract"},
                    files=inventory(args.case.parent))
    require(args.result, "supply result.json")
    return check(case,args.result,args.fields,args.artifacts)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except Exception as e:
        print(json.dumps(dict(status="missing_material" if isinstance(e, FileNotFoundError) else "failed",
                              error=type(e).__name__, detail=str(e)),ensure_ascii=False),file=sys.stderr)
        sys.exit(2)
