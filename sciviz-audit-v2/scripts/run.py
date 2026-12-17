"""One-source analysis runner. Work in a new output directory per analysis."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import time
import warnings
from importlib.metadata import version, PackageNotFoundError

sys.dont_write_bytecode = True
from case import read, write, sha

HERE = Path(__file__).resolve().parent


def save(out, doc):
    write(out/"analysis.json", doc)
    if (out/"result.json").exists():
        return
    draft = {"case_id":doc["case_id"], "status":"partial", "analysis":"analysis.json",
             "limitations":["Draft only. Bind the original output contract and verify findings before delivery."]}
    write(out/"result.json", draft)


def run(spec, out, cid=None, replay=None):
    start = time.perf_counter()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Use an empty output folder to avoid stale or mixed evidence")
    doc = {"case_id":cid if cid is not None else spec.get("case_id"),
           "status":"PARTIAL","figures":{}, "limitations":[], "changes":[], "artifacts":{}}
    save(out, doc)
    try:
        from source import acquire, clean
        from draw import choose, render
        import matplotlib.pyplot as plt
        repro = out/"reproduce"
        repro.mkdir()
        for script in HERE.glob("*.py"):
            shutil.copyfile(script, repro/script.name)
        requirements = HERE.parent/"requirements.txt"
        if not requirements.is_file():
            requirements = HERE/"requirements.txt"
        if requirements.is_file():
            shutil.copyfile(requirements, repro/"requirements.txt")
        versions = {"python":sys.version.split()[0]}
        import sqlite3
        versions.update(sciviz="2.0.0",sqlite=sqlite3.sqlite_version)
        for package in ("matplotlib","numpy","pandas","scipy","pillow","openpyxl","xlrd","jsonschema"):
            try:
                versions[package] = version(package)
            except PackageNotFoundError:
                versions[package] = "not installed"
        write(repro/"versions.json", versions)
        write(repro/"spec.json", dict(spec,case_id=doc["case_id"]))
        df, origin = acquire(spec, out)
        doc["source"] = origin
        if origin.get("sql"):
            from queries import aggregate_risk
            hazards=aggregate_risk(spec["input"],origin["sql"])
            if hazards:
                raise ValueError("Unverified SQL aggregate. Select raw rows first. "+str(hazards))
        if replay:
            prev = read(replay)
            if origin["sha256"] != prev["sha256"] or origin.get("crosscheck") != prev.get("crosscheck"):
                raise ValueError("Source or comparison digest changed since original run")
        if origin.get("nonunique_key_rows") or origin.get("blank_key_rows"):
            doc["limitations"].append("Key is not unique and complete. Verify unit of observation before inference.")
        if origin.get("inferred_headerless"):
            doc["limitations"].append("Numeric first row kept. Verify headerless data and supply dictionary-ordered header.")
        if not origin.get("key") and not all(f.get("experimental_unit") for f in spec.get("figures",[])):
            doc["limitations"].append("n counts records, not verified independent units. See snapshot row indices.")
        if origin["duplicate_full_rows_including_first"]:
            doc["limitations"].append("Full-row duplicates retained. Resolve independence before interpreting n.")
        if "crosscheck" in origin and not origin["crosscheck"]["matched"]:
            doc["limitations"].append("Source mismatch: review crosscheck before interpretation")
        if not spec.get("figures"):
            raise ValueError("Specify figures after reading the task")
        for num, item in enumerate(spec["figures"], 1):
            name = item.get("id", "fig%02d" % num)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) or (out/name).exists():
                raise ValueError("Choose unique alphanumeric figure IDs (dash and underscore allowed)")
            folder = out/name
            folder.mkdir()
            entry = doc["figures"][name] = {"status":"PARTIAL", "folder":name}
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", UserWarning)
                try:
                    f = dict(item)
                    choose(f)
                    d, log, counts = clean(df, spec, f)
                    d.to_csv(folder/"cleaned.csv", index=False)
                    log.to_csv(folder/"changes.csv", index=False)
                    entry.update(counts=counts, data=name+"/cleaned.csv", changes=name+"/changes.csv")
                    doc["changes"].append({"figure":name, "actions":counts["actions"], "file":entry["changes"]})
                    if d.empty:
                        raise ValueError("No valid records after declared analysis rules")
                    if f.get("test") and (origin.get("nonunique_key_rows") or origin.get("blank_key_rows")) and not f.get("pair") and not f.get("experimental_unit"):
                        raise ValueError("Resolve repeated or missing source keys before independent inference")
                    entry.update(render(d, f, spec, folder, counts))
                    entry.update(statistics=name+"/statistics.json", caption=name+"/caption.md",
                                 audit=name+"/audit.json", mapping=name+"/mapping.json")
                except Exception as e:
                    entry.update(status="FAIL", error=type(e).__name__+": "+str(e))
                finally:
                    plt.close("all")
                if caught:
                    entry["warnings"] = list(dict.fromkeys(str(m.message) for m in caught))[:20]
                    if entry["status"]=="PASS":
                        entry["status"]="WARN"
            save(out, doc)
        states = [v["status"] for v in doc["figures"].values()]
        doc["status"] = ("FAIL" if all(v=="FAIL" for v in states) else "PARTIAL" if "FAIL" in states or not origin.get("crosscheck",{}).get("matched",True)
                         else "WARN" if "WARN" in states or doc["limitations"] else "PASS")
    except Exception as e:
        doc.update(status="BLOCKED" if isinstance(e,(FileNotFoundError,KeyError,ImportError)) else "FAIL",
                   error=type(e).__name__+": "+str(e))
    doc["seconds"] = round(time.perf_counter()-start, 4)
    lines = ["# Analysis | "+str(doc["case_id"]), "", "Run status: "+doc["status"], ""]
    if "error" in doc:
        lines.append(doc["error"])
    for k, v in doc["figures"].items():
        lines += ["## "+k+" · "+v["status"], v.get("rationale", v.get("error", ""))]
        if v.get("caption"):
            lines += [(out/v["caption"]).read_text(encoding="utf8"),
                      f"[Statistics]({k}/statistics.json) · [Audit]({k}/audit.json) · [Source mapping]({k}/mapping.json)"]
    lines += ["", "## Limits"] + ["- "+m for m in doc["limitations"]]
    (out/"report.md").write_text("\n\n".join(lines)+"\n", encoding="utf8")
    doc["artifacts"] = {p.relative_to(out).as_posix():sha(p) for p in out.rglob("*")
                        if p.is_file() and p.name not in ("analysis.json","result.json")}
    save(out, doc)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--case",type=Path)
    ap.add_argument("--input",help="Alternate source location, relative to current directory")
    ap.add_argument("--verify-source",type=Path,help="Prior source.json; require identical hashes")
    args = ap.parse_args()
    spec = read(args.spec)
    if args.input:
        spec["input"] = args.input
    doc = run(spec,args.out,read(args.case)["case_id"] if args.case else None,args.verify_source)
    print(json.dumps({k:v for k,v in doc.items() if k not in ("artifacts","source")}, ensure_ascii=False, indent=2))
    return 0 if doc["status"] in ("PASS","WARN") else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(json.dumps({"status":"BLOCKED","error":str(e)},ensure_ascii=False),file=sys.stderr)
        sys.exit(2)
