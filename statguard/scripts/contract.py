"""Inspect the actual case and check a final projection. Only stdlib needed for discovery."""
import argparse
import json
import sqlite3
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def quote(s):
    return '"' + s.replace('"', '""') + '"'


def tables(db):
    schema = {}
    for name, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        schema[name] = dict(ddl=sql, columns=db.execute("pragma table_info(" + quote(name) + ")").fetchall(),
                            foreign_keys=db.execute("pragma foreign_key_list(" + quote(name) + ")").fetchall())
    return schema


def keys(contract):
    if isinstance(contract, str):
        return []
    if isinstance(contract, list):
        fields = contract
    elif isinstance(contract, dict):
        fields = (contract.get("properties") or contract.get("fields") or contract.get("required_fields")
                  or contract.get("required") or contract)
        if isinstance(fields, dict):
            return list(fields)
    else:
        return []
    if not isinstance(fields, list):
        return []
    return [k for f in fields if (k := f if isinstance(f, str) else
            (f.get("name") or f.get("key") or f.get("field")) if isinstance(f, dict) else None)]


def check(case, data):
    contract = case["output_contract"]
    if "case_id" not in case or data.get("case_id") != case["case_id"]:
        raise ValueError("case_id mismatch")
    missing = [k for k in keys(contract) if k not in data or data[k] in ("", None, [], {})]
    if missing:
        raise ValueError(f"Missing or empty contract fields, review explicitly: {missing}")
    mode = "keys only; inspect semantic requirements and nested types manually"
    if isinstance(contract, dict) and "properties" in contract:
        import jsonschema
        jsonschema.validate(data, contract)
        mode = "JSON Schema; review meaning and file paths separately"
    if not keys(contract):
        raise ValueError("Unrecognized contract: read verbatim and verify manually")
    print("Verified:", mode)


def inspect_case(path):
    case = read(path)
    print(json.dumps(dict(case_id=case.get("case_id"), output_contract=case.get("output_contract"),
                          case_keys=list(case)), ensure_ascii=False, indent=2))
    for p in sorted(path.parent.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        print(p.relative_to(path.parent), p.stat().st_size)
        if p.suffix.lower() in (".sqlite", ".sqlite3", ".db"):
            try:
                db = connect(p)
                print(json.dumps(tables(db), ensure_ascii=False))
                db.close()
            except sqlite3.Error as e:
                print("SQLite inspection failed:", e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("case", type=Path)
    ap.add_argument("--result", type=Path)
    args = ap.parse_args()
    if args.result:
        check(read(args.case), read(args.result))
    else:
        inspect_case(args.case)
