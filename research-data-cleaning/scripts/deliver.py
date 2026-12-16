"""Build an auditable, contract-bound delivery from real materials. Python 3.10+."""
import argparse
import csv
import json
import os
import sys
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
import case as contract
from clean import require, digest, load, execute, VERSION, unique_pairs
from ingest import stage, inside
from evidence import summarize_cells, narrative
from verify import check as check_core

MODULES=("clean.py","case.py","ingest.py","verify.py","evidence.py","storage.py","deliver.py")
DEFAULT={"clean":"cleaned.csv","quality":"quality.json","changes":"changes.jsonl",
         "summary":"quality.md","all":"decisions.csv","groups":"duplicates.json","samples":"samples.csv"}
ALIASES={"cleaned_data":"rows","cleaned_rows":"rows","quality_report":"quality",
         "change_records":"changes","change_log":"changes","duplicates":"groups",
         "duplicate_groups":"groups","review":"review_rows","excluded":"excluded_rows",
         "data_dictionary":"rules","cleaning_rules":"rules","evidence":"sources",
         "provenance":"sources","execution_status":"status","limitations":"uncertainty"}


def encode(x):
    if isinstance(x,Decimal):
        require(x.is_finite(),"non-finite decimal")
        return format(x,"f")
    if isinstance(x,dict):
        return "{"+",".join(encode(k)+":"+encode(v) for k,v in x.items())+"}"
    if isinstance(x,(list,tuple)):
        return "["+",".join(map(encode,x))+"]"
    return json.dumps(x,ensure_ascii=False,allow_nan=False)


def write(path,x):
    path.parent.mkdir(exist_ok=True,parents=True)
    path.write_text(encode(x)+"\n",encoding="utf8",newline="\n")


def read_exact(path):
    return json.loads(path.read_text(encoding="utf-8-sig"),parse_float=Decimal,
                      object_pairs_hook=unique_pairs,parse_constant=contract.reject)


def select(ctx, spec):
    """A binding can be a dotted path, a nested object, or a list of bindings."""
    if isinstance(spec,dict):
        return {k:select(ctx,v) for k,v in spec.items()}
    if isinstance(spec,list):
        return [select(ctx,v) for v in spec]
    require(isinstance(spec,str) and spec,"binding must be a nonempty path")
    value=ctx
    for token in spec.split("."):
        require(isinstance(value,dict) and token in value,"unbound path "+spec)
        value=value[token]
    return value


def write_table(file,columns,rows):
    require(len(columns)==len(set(columns)),"output column collision")
    with file.open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=columns,lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k:encode(x) if isinstance(x,(list,dict,bool,Decimal)) else x for k,x in r.items()})


def emit_tables(out, paths, parts, rules, index, originals, plan):
    details=["record","id","location","metric","raw_value","raw_unit","candidate","value","unit",
             "state","action","eligible","flags","winner","group","evidence"]
    rows=parts["all_rows"]
    write_table(out/paths["all"],details,({k:r[k] for k in details} for r in rows))
    samples={}
    for r in rows:
        strata=["state/"+r["state"],"action/"+r["action"],*("flag/"+x for x in r["flags"])]
        if r["eligible"] and Decimal(r["candidate"])==0:
            strata.append("value/true_zero")
        if r["transform"] and r["candidate"] is not None:
            strata.append("unit/"+r["metric"]+"/"+r["transform"]["from"])
        for k in r["changed_keys"]:
            strata.append("key/"+k)
        for label in strata:
            samples.setdefault(label,{"stratum":label,**{k:r[k] for k in details}})
    parts["samples"]=list(samples.values())
    write_table(out/paths["samples"],["stratum",*details],parts["samples"])
    fields=plan.get("row_fields")
    if fields:
        require(isinstance(fields,dict),"row_fields must map output names to row attributes")
        clean=[select(r,fields) for r in parts["rows"]]
        columns=list(fields)
        require(any(v=="value" or v=="value_text" or v=="fields."+rules["value"] for v in fields.values()),
                "row_fields must include a cleaned value")
    else:
        extra=["_record","_state","_flags"]
        columns=list(index[0]["projected"])+extra
        clean=[{**r["fields"],"_record":r["record"],"_state":r["state"],"_flags":r["flags"],
                rules["value"]:r["value"]} for r in parts["rows"]]
    parts["selected"]=parts["rows"]
    parts["rows"]=clean
    write_table(out/paths["clean"],columns,clean)
    parts["clean_path"]=paths["clean"]
    parts["quality_path"]=paths["quality"]
    write(out/paths["quality"],parts["quality"])
    write(out/paths["groups"],parts["groups"])
    with (out/paths["changes"]).open("w",encoding="utf8",newline="\n") as f:
        for change in parts["changes"]:
            f.write(encode(change)+"\n")
    (out/paths["summary"]).write_text(parts["report"],encoding="utf8",newline="\n")
    if "wide" in paths:
        # Cell-level inverse projection: retain each original row, clear excluded/review values.
        headers=list(originals[0]["raw"])
        require(all(list(x["raw"])==headers for x in originals),"wide export needs compatible headers")
        wide=[dict(x["raw"]) for x in originals]
        unit_targets={}
        for r,ref in zip(rows,index):
            row=ref["source_row"]
            wide[row][ref["source_column"]]=r["value"]
            for k,src in ref["columns"].items():
                if k in rules["key"]:
                    wide[row][src]=r["key"][k]
                if k==rules.get("unit") and r["eligible"]:
                    require(unit_targets.get((row,src),r["unit"])==r["unit"],"shared unit collision")
                    unit_targets[row,src]=r["unit"]
                    wide[row][src]=r["unit"]
        write_table(out/paths["wide"],headers,wide)
        parts["wide_rows"]=wide


def read_csv(path):
    with path.open(encoding="utf8",newline="") as f:
        return list(csv.DictReader(f,strict=True))


def audit(out,paths,parts,index,rules,plan):
    records=read_csv(out/paths["all"])
    final=read_csv(out/paths["clean"])
    q=read_exact(out/paths["quality"])
    t=q["totals"]
    require(len(records)==len(index)==t["raw"],"input cell count")
    counts=Counter(r["action"] for r in records)
    require((counts["keep"],counts["exclude_duplicate"],counts["review"])==
            (t["kept"],t["excluded"],t["review"]),"three-way partition")
    kept=[r for r in records if r["action"]=="keep"]
    require(len(final)==len(kept)==t["kept"],"clean table count")
    require(sum(r["value"]!="" for r in kept)==t["eligible"],"nonnull numerator")
    checks=0
    for r,ref in zip(records,index):
        require(json.loads(r["location"])==ref["location"] and r["raw_value"]==ref["projected"][rules["value"]],
                "source locator/value mismatch")
        require((r["value"]!="")== (r["action"]=="keep" and r["state"]=="observed"), "value leaked")
        if r["value"]!="":
            require(Decimal(r["value"])==parts["all_rows"][int(r["record"])-2]["value"],"decimal changed")
            checks+=1
    for p,d in zip(parts["rows"],final):
        for k,x in p.items():
            expected="" if x is None else x if isinstance(x,str) else encode(x)
            require(d[k]==expected,"cleaned cell mismatch: "+k)
    if "wide" in paths:
        wide=read_csv(out/paths["wide"])
        for ref,r in zip(index,records):
            require(wide[ref["source_row"]][ref["source_column"]]==r["value"],"inverse projection")
    flags=Counter()
    for row in records:
        flags.update(json.loads(row["flags"]))
    require(dict(flags)==q["issues"],"issue count drift")
    sampled=read_csv(out/paths["samples"])
    coverage={r["stratum"] for r in sampled}
    require(all("flag/"+flag in coverage for flag in flags),"missing flag example")
    require(all("state/"+state in coverage for state in q["states"]),"missing state example")
    for sample in sampled:
        actual=records[int(sample["record"])-2]
        require(all(sample[k]==v for k,v in actual.items()),"sample lost source link")
    require(sum(b["n"] for b in q["source_fields"])==len(records),"source field totals")
    for field in q["source_fields"]:
        matches=[r for r,ref in zip(records,index) if (ref["location"]["file"],ref["location"]["pointer"],ref["source_column"])==
                 (field["file"],field["pointer"],field["field"])]
        require(len(matches)==field["n"] and dict(Counter(r["state"] for r in matches))==field["states"],
                "source states drift")
        require([int(r["record"]) for r in matches if r["action"]=="keep" and not r["value"]]==field["null_after_ids"],
                "source final null ids drift")
    return dict(reconciled=True,checked_cells=len(records),checked_values=checks,clean_rows=len(final),
                totals=t,scope="CSV/ledger/quality reconciliation; confirm dictionary interpretation separately")


def contract_result(case,plan,ctx):
    bindings=plan.get("bindings",{})
    fields=contract.declared(case.get("output_contract"))
    require(fields or bindings,"read output_contract and supply explicit bindings")
    result={"case_id":case["case_id"]}
    unknown=[]
    for k in dict.fromkeys([*fields,*bindings]):
        if k=="case_id":
            continue
        source=bindings.get(k,k if k in ctx else ALIASES.get(k))
        if source is None:
            result[k]=None
            unknown.append(k)
        else:
            result[k]=select(ctx,source)
    return result,unknown


def hashes(folder):
    return {p.relative_to(folder).as_posix():digest(p.read_bytes()) for p in sorted(folder.rglob("*"))
            if p.is_file() and p!=folder/"manifest.json"}


def build(casefile,planfile,out):
    case=contract.read(casefile)
    plan=read_exact(planfile)
    require(not set(plan)-{"tables","rules","sources","bindings","row_fields","artifacts","status_map","notes"},
            "unknown plan option")
    require(case.get("case_id") not in (None,""),"missing case_id")
    root=casefile.parent
    rules=plan["rules"]
    if isinstance(rules,str):
        rules=read_exact(inside(planfile.parent,rules))
    require("case_id" not in rules or rules["case_id"]==case["case_id"],"check case_id in rules")
    rules["case_id"]=case["case_id"]
    require(plan.get("sources"),"cite actual dictionary and work order inputs under sources")
    paths={**DEFAULT,**plan.get("artifacts",{})}
    require(set(paths)<=set(DEFAULT)|{"wide"} and len(set(v.casefold() for v in paths.values()))==len(paths),
            "bad artifact name or duplicate")
    for name in paths.values():
        require(Path(name).name==name and name not in (".","..","") and name.casefold() not in
                ("result.json","audit","manifest.json","verification.json") and not any(ch in name for ch in "/\\:"),
                "artifact must be a plain unique filename")
    auditdir=out/"audit"
    auditdir.mkdir(parents=True)
    for name in MODULES:
        script=Path(__file__).with_name(name)
        (auditdir/"code").mkdir(exist_ok=True)
        (auditdir/"code"/name).write_bytes(script.read_bytes())
    files=[casefile.name,*plan["sources"],*(t if isinstance(t,str) else t["file"] for t in plan["tables"])]
    sources=[]
    for file in dict.fromkeys(files):
        src=inside(root,file)
        name=Path(file).as_posix()
        dst=auditdir/"source"/name
        dst.parent.mkdir(exist_ok=True,parents=True)
        data=src.read_bytes()
        dst.write_bytes(data)
        sources.append(dict(file=name,sha256=digest(data),bytes=len(data)))
    plan["rules"]=rules
    write(auditdir/"plan.json",plan)
    index, originals, tables=stage(auditdir/"source",plan["tables"],rules,auditdir/"projected.csv")
    projected={**rules,"encoding":"utf-8-sig","delimiter":","}
    write(auditdir/"projected_rules.json",projected)
    core=auditdir/"core"
    execute(auditdir/"projected.csv",auditdir/"projected_rules.json",core)
    check_core(core,True)
    ledger=[load(s) for s in (core/"ledger.jsonl").read_text(encoding="utf8").split("\n") if s]
    report=load((core/"report.json").read_text(encoding="utf8"))
    write(auditdir/"source_index.json",index)
    write(auditdir/"original_rows.json",originals)
    ctx=summarize_cells(ledger,index,originals,rules,report)
    ctx["uncertainty"][:]=[x.replace("review.csv","audit/core/review.csv").replace("inspect ledger","inspect audit/core/ledger.jsonl")
                          for x in ctx["uncertainty"]]
    ctx.update(case_id=case["case_id"],sources=sources,tables=tables,rules=rules,artifacts=paths,
               report=narrative(ctx),notes=plan.get("notes",{}))
    ctx["quality"]["input_tables"]=tables
    ctx["quality"]["source_row_count"]=len(originals)
    emit_tables(out,paths,ctx,rules,index,originals,plan)
    verified=audit(out,paths,ctx,index,rules,plan)
    status="partial" if report["status"]=="partial" else "completed"
    ctx["verification"]=verified
    ctx["status"]=plan.get("status_map",{}).get(status,status)
    result,missing=contract_result(case,plan,ctx)
    write(out/"result.json",result)
    errors=[]
    if missing:
        errors.append("Unmapped fields: "+", ".join(missing))
    try:
        contract.check(case,out/"result.json",list(plan.get("bindings",{})),[paths["clean"],paths["quality"]])
        require(read_exact(out/"result.json")==result,"result precision or type mismatch")
    except (ValueError,TypeError,OverflowError) as e:
        errors.append(str(e))
    if errors:
        ctx["status"]=plan.get("status_map",{}).get("partial","partial")
        ctx["uncertainty"]=[*ctx["uncertainty"],*errors]
        result,_=contract_result(case,plan,ctx)
        write(out/"result.json",result)
        status="partial"
    write(out/"verification.json",{**verified,"errors":errors,"contract_fields":list(result),
          "binding_review":missing,"status":status,"uncertainty":ctx["uncertainty"]})
    replay=["python","-B","audit/code/deliver.py","--case","audit/source/"+casefile.name,
            "--plan","audit/plan.json","--out","../replay"]
    write(out/"manifest.json",dict(version=VERSION,python=sys.version.split()[0],case_id=case["case_id"],
          seed=None,replay_argv=replay,sha256=hashes(out)))
    return dict(case_id=case["case_id"],status=status,totals=ctx["totals"],errors=errors,
                uncertainty=ctx["uncertainty"])


def run(casefile,planfile,out,check_only=False):
    if not check_only:
        require(not out.exists() or (out.is_dir() and not any(out.iterdir())),"use a new or empty output directory")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        tmp=Path(td)/"run"
        result=build(casefile,planfile,tmp)
        if check_only:
            original=read_exact(out/"manifest.json")
            old=original["sha256"]
            current=hashes(out)
            replay=hashes(tmp)
            bad=[k for k in sorted(set(old)|set(current)|set(replay))
                 if old.get(k)!=current.get(k) or old.get(k)!=replay.get(k)]
            require(not bad,"delivery mismatch: "+str(bad[:8]))
            require(original==read_exact(tmp/"manifest.json"),"manifest mismatch or Python version changed")
            return {**result,"replay":"passed","files_checked":len(current)}
        if out.exists():
            for src in sorted(tmp.iterdir(),key=lambda p:p.name=="result.json"):
                require(not (out/src.name).exists(),"destination occupied")
                os.rename(src,out/src.name)
        else:
            os.rename(tmp,out)
        return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",type=Path,default=Path("/input/case.json"))
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--out",type=Path,default=Path("/app/output"))
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    try:
        res=run(args.case,args.plan,args.out,args.check)
        print(encode(res))
        sys.exit(3 if res["errors"] else 0)
    except Exception as e:
        print(encode(dict(status="missing_material" if isinstance(e,FileNotFoundError) else "failed",
                          error=type(e).__name__,detail=str(e))),file=sys.stderr)
        sys.exit(2)
