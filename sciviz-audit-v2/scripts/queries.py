"""Execute a case-derived list of parameterized read-only SQLite queries; preserve each outcome."""
from pathlib import Path
import argparse
import json
import re
import sys

from case import read, write, sha, quote
from source import query


def aggregate_risk(db,sql):
    """Conservative screen for plain AVG/SUM/TOTAL. Never silently cast text to zero."""
    risk=[]
    functions=re.findall(r"\b(?:avg|sum|total)\s*\(",sql,re.I)
    if not functions:
        return risk
    table=re.search(r'\bfrom\s+("[^"]+"|\w+)',sql,re.I)
    columns=re.findall(r'\b(?:avg|sum|total)\s*\(\s*(?:"[^"]+"\.|\w+\.)?("[^"]+"|\w+)\s*\)',sql,re.I)
    if len(columns)!=len(functions) or not table or re.search(r"\b(join|union|with)\b",sql,re.I):
        return ["Complex aggregate. Independently verify pre-aggregation values and SQL type coercion."]
    for c in set(columns):
        col=quote(c.strip('"'))
        tbl=quote(table[1].strip('"'))
        stmt=f"SELECT typeof({col}) AS storage, count(*) AS n FROM {tbl} GROUP BY typeof({col})"
        kinds=query(db,stmt)
        if not set(kinds.storage)<= {"integer","real","null"}:
            risk.append({"column":c,"all_table_storage":dict(zip(kinds.storage,kinds.n)),
                         "reason":"SQLite can count text as zero. Inspect selected raw cells, validate and aggregate separately."})
    return risk


def execute(db, plan, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    result = {"database": Path(db).name, "sha256":sha(db), "queries":{}, "status":"PARTIAL"}
    for job in plan:
        name = job["id"]
        if not re.fullmatch("[A-Za-z0-9_-]+",name) or name in result["queries"]:
            raise ValueError("Need unique file-safe query IDs")
        entry = result["queries"][name] = dict(job)
        try:
            frame = query(db, job["sql"], job.get("params", []))
            if not frame.columns.is_unique:
                raise ValueError("Alias duplicate output columns")
            path = out/(name+".csv")
            frame.to_csv(path, index=False)
            entry.update(file=path.name, rows=len(frame), columns=list(frame.columns), sha256=sha(path),
                         null_counts=frame.isna().sum().to_dict(), status="OK" if len(frame) else "EMPTY")
            if len(frame) <= 100:
                entry.update(records=frame.to_dict(orient="records"))
            issues=aggregate_risk(db,job["sql"])
            if len(frame) and frame.isna().all(axis=0).any():
                issues.append("All NULL result column. Distinguish no matches from missing values.")
            if issues:
                entry.update(status="REVIEW",issues=issues)
        except Exception as e:
            entry.update(status="FAILED", reason=str(e))
        write(out/"queries.json",result)
    if not result["queries"]:
        raise ValueError("No queries")
    result["status"] = "OK" if all(v["status"]=="OK" for v in result["queries"].values()) else "REVIEW"
    write(out/"queries.json",result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args()
    doc = execute(a.db,read(a.plan),a.out)
    print(json.dumps({k:v["status"] for k,v in doc["queries"].items()}))
    sys.exit(0 if doc["status"]=="OK" else 2)
