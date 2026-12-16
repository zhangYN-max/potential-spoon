"""Execute a case-derived list of parameterized read-only SQLite queries; preserve each outcome."""
from pathlib import Path
import argparse
import json
import re
import sys

from case import read, write, sha
from source import query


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
