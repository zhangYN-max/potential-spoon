"""Case adapter. No network. Each run writes a new case delivery in an empty folder."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
from case import read, write, sha, fields, finish, resolve, local, numeric_bindings

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent


def ref(name,part=""):
    return {"$from":name+"#"+part}


def file(name):
    return {"$path":name}


def catalogue(out,doc,plan,sql):
    plots={}
    stats={}
    audit={}
    captions=[]
    paths=[]
    evidence=[file("viz/source.json"),file("viz/snapshot.csv")] if "source" in doc else []
    if sql:
        evidence.append(file("sql/queries.json"))
    cautions=list(doc["limitations"])
    if doc.get("error"):
        cautions.append(doc["error"])
    text=["# "+str(doc["case_id"]),"","## Analysis"]
    for key,v in doc["figures"].items():
        p="viz/"+key+"/"
        text+=["## "+key+" · "+v["status"],v.get("rationale",v.get("error",""))]
        if v.get("error"):
            cautions.append(key+" "+v["error"])
        if not v.get("statistics"):
            continue
        stats[key]=ref(p+"statistics.json")
        imgs=[file(p+s) for s in v["files"]]
        paths+=imgs
        cap=ref(p+"caption.md")
        captions.append(cap)
        plots[key]=dict(files=imgs,kind=v["kind"],caption=cap,n=v["counts"]["used"],
                        rationale=v["rationale"],data=file(p+"cleaned.csv"),mapping=file(p+"mapping.json"))
        audit[key]=dict(checks=v["checks"],failed=v["failed"],alerts=v["alerts"],audit=file(p+"audit.json"),
                        changes=file(p+"changes.csv"),recalculation=file(p+"recalculation.json"))
        evidence.extend([file(p+"mapping.json"),file(p+"statistics.json"),file(p+"audit.json")])
        cautions.extend(key+" "+str(s) for s in v["alerts"]+v.get("warnings",[]))
        if v["counts"]["actions"]:
            cautions.append(key+" changes "+str(v["counts"]["actions"])+". Verify exclusions and flags in "+p+"changes.csv.")
        if v["failed"]:
            cautions.append(key+" failed "+str(v["failed"]))
        preview=next((p+s for s in v["files"] if s.endswith((".png",".svg"))),None)
        if preview:
            text.append("!["+key+"]("+preview+")")
        text+=[resolve(cap,out).strip()," · ".join("["+s+"]("+p+s+")" for s in v["files"]+["statistics.json","audit.json","mapping.json","changes.csv"])]
    if sql:
        for k,q in sql["queries"].items():
            text+=["## SQL "+k+" · "+q["status"],q["sql"],str(q.get("rows","?"))+" returned rows"]
            if q.get("file"):
                text+=["[Returned records](sql/"+q["file"]+")"]
            if q["status"]!="OK":
                cautions.append("Query "+k+" "+q["status"]+" "+str(q.get("issues",q.get("reason",""))))
    notes=plan.get("uncertainty",[])
    cautions+=notes if isinstance(notes,list) else [notes]
    if not cautions:
        cautions=["Descriptive results are limited to the observed sample. Population generalization requires design evidence."]
    main=plan.get("interpretation")
    if main:
        main=resolve(main,out)
        text+=["## Interpretation",main if isinstance(main,str) else json.dumps(main,ensure_ascii=False,indent=2)]
    text+=["## Limits"]+["- "+v for v in cautions]
    text+=["## Reproduction","From the delivery directory run `python -B replay.py ../new-output` with the recorded environment. See [plan](plan.json) and [versions](viz/reproduce/versions.json)."]
    (out/"report.md").write_text("\n\n".join(text)+"\n",encoding="utf8")
    changes=[dict(figure=x["figure"],actions=x["actions"],file=file("viz/"+x["file"])) for x in doc["changes"]]
    base={"analysis":{"statistics":stats,"figures":plots,"interpretation":main,"report":file("report.md")},
          "statistics":stats,"figures":plots,"figure_files":paths,"captions":captions,
          "sources":evidence,"uncertainty":cautions,"changes":changes,"quality":audit,
          "report":file("report.md"),"code":file("replay.py"),"rules":file("plan.json"),
          "cleaned_data":[p["data"] for p in plots.values()],"source":doc.get("source")}
    if sql:
        base["queries"]=ref("sql/queries.json","/queries")
    if captions:
        base.update(caption=captions[0],figure=paths[0])
    if main:
        base["findings"]=main
    base.update(numeric_bindings(out))
    return base


ALIASES={
 "analysis":"results result main_result analysis_results analysis_result output main_results 分析结果 主结果",
 "statistics":"stats summary_stats summary_statistics descriptive_statistics 统计结果",
 "figures":"plots charts visualizations figure_manifest 图表",
 "figure":"plot chart figure_path plot_path",
 "figure_files":"figure_paths plot_paths artifacts",
 "sources":"evidence references citations provenance evidence_sources source_locations source_refs 证据 来源",
 "uncertainty":"limitations uncertainties caveats limits anomalies 异常说明 不确定性",
 "changes":"change_log change_records cleaning_log transformations cleaning_steps 变更记录",
 "status":"run_status execution_status 运行状态",
 "quality":"quality_checks quality_control validation checks qc 质量检查",
 "code":"script reproduction_code plotting_code",
 "queries":"query_results sql_results",
 "cleaned_data":"clean_data cleaned_tables",
 "findings":"answer conclusions key_findings interpretation conclusion",
 "report":"report_path"
}


def bind(case,base,plan,issues):
    contract=case.get("output_contract")
    names=plan.get("keys",fields(contract))
    props=contract.get("properties",{}) if isinstance(contract,dict) else {}
    override=plan.get("binding",{})
    aliases={a:k for k,v in ALIASES.items() for a in v.split()}
    if not names:
        names=list(override) or ["status","analysis","sources","uncertainty","changes","quality","code"]
        if contract and "keys" not in plan:
            issues.append("Parse the output contract and specify keys.")
    result=dict(override)
    base["status"]="PARTIAL"
    for name in names:
        if name=="case_id" or name in override:
            continue
        key=aliases.get(name.lower(),name.lower())
        value=base.get(name,base.get(key))
        t=props.get(name,{}).get("type") if isinstance(props.get(name),dict) else None
        if t=="array" and key=="figures" and value:
            value=[dict(id=k,**v) for k,v in value.items()]
        if t=="string" and key=="uncertainty":
            value=" ".join(value)
        if value is None or value==[] or value=={}:
            issues.append("Supply an explicit binding for "+name)
        result[name]=value
    return result


def deliver(root,work,out,plan=None,override=None):
    from planner import inside, propose
    from run import run
    from queries import execute
    root,work,out=[Path(p).resolve() for p in (root,work,out)]
    if out.is_relative_to(root) or work.is_relative_to(root) or work.is_relative_to(out):
        raise ValueError("Use distinct input, work and delivery directories")
    case=read(inside(root,"case.json"))
    cid=case.get("case_id")
    work.mkdir(parents=True,exist_ok=True)
    out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Choose an empty delivery directory. Preserve previous evidence.")
    write(out/"result.json",{"case_id":cid,"status":"PARTIAL","uncertainty":["Inventory and calculations pending."]})
    try:
        inferred=plan is None
        if inferred:
            plan,issues,inv=propose(root,case)
            write(work/"inventory.json",inv)
            write(work/"proposed.json",plan)
        else:
            plan=dict(plan)
            issues=[]
        if override is not None:
            plan["binding"]=override
        if not plan.get("figures") or "input" not in plan:
            raise ValueError("Review proposed.json. "+str(issues or "Missing input or figures"))
        if "case_id" in plan and plan["case_id"]!=cid:
            raise ValueError("Plan belongs to a different case")
        spec={k:v for k,v in plan.items() if k not in
              ("binding","keys","queries","database","interpretation","uncertainty","resources","requirements")}
        names=["case.json",spec["input"]]+list(plan.get("resources",[]))
        names.extend(k for k in ("task.md","dictionary.json","data_dictionary.json") if (root/k).is_file())
        if spec.get("compare"):
            names.append(spec["compare"]["input"])
        db=plan.get("database",spec["input"])
        if plan.get("queries"):
            names.append(db)
        hashes={}
        for name in dict.fromkeys(names):
            src=inside(root,name)
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("Plan paths must be relative inside input")
            dst=out/"inputs"/name
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(src,dst)
            hashes[name]=sha(dst)
        write(out/"input_hashes.json",hashes)
        if inferred and issues:
            write(out/"draft_notes.json",issues)
        write(out/"plan.json",plan)
        shutil.copyfile(HERE/"replay.py",out/"replay.py")
        spec["input"]=str(out/"inputs"/spec["input"])
        if spec.get("compare"):
            spec["compare"]=dict(spec["compare"],input=str(out/"inputs"/spec["compare"]["input"]))
        sql=execute(out/"inputs"/db,plan["queries"],out/"sql") if plan.get("queries") else None
        if sql and sql["status"]!="OK":
            issues.append("Resolve SQL warnings, empty sets or failures.")
        doc=run(spec,out/"viz",cid)
        # The low-level provisional JSON is superseded by the root case result.
        (out/"viz"/"result.json").unlink(missing_ok=True)
        if doc["status"] not in ("PASS","WARN"):
            issues.append(doc.get("error","Check failed panels in viz/analysis.json"))
        if doc.get("source",{}).get("inferred_headerless"):
            issues.append("Verify or declare header explicitly.")
        if doc.get("source",{}).get("crosscheck",{}).get("matched") is False:
            issues.append("Reconcile differences between source versions.")
        base=catalogue(out,doc,plan,sql)
        binding=bind(case,base,plan,issues)
        write(work/"available.json",base)
        for k,v in list(binding.items()):
            try:
                loaded=resolve(v,out)
                if loaded in ([],{},None,""):
                    issues.append("Empty result field "+k)
            except Exception as e:
                issues.append("Unresolved "+k+" "+str(e))
                binding[k]=None
        for req in plan.get("requirements",[]):
            try:
                if not req.get("evidence"):
                    raise ValueError("no evidence")
                for p in req["evidence"]:
                    local(out,p)
            except Exception as e:
                issues.append(str(req.get("item"))+" "+str(e))
        state="PARTIAL" if issues else doc["status"]
        for k in binding:
            if k.lower() in ["status"]+ALIASES["status"].split() and k not in plan.get("binding",{}):
                binding[k]=state
        write(out/"review.json",dict(status=state,issues=issues,uncertainty=base["uncertainty"],
              sources=base["sources"],changes=base["changes"],requirements=plan.get("requirements",[])))
        report=finish(case,out,binding,plan.get("keys"))
        if report["issues"] and state!="PARTIAL":
            for k in binding:
                if k.lower() in ["status"]+ALIASES["status"].split() and k not in plan.get("binding",{}):
                    binding[k]="PARTIAL"
            write(out/"review.json",dict(read(out/"review.json"),status="PARTIAL",issues=report["issues"]))
            finish(case,out,binding,plan.get("keys"))
        return finish(case,out,{},plan.get("keys"),True)
    except Exception as e:
        error=type(e).__name__+" "+str(e)
        write(out/"result.json",dict(case_id=cid,status="BLOCKED",uncertainty=[error]))
        write(out/"contract_check.json",dict(check="REVIEW",issues=[error]))
        raise


def cli():
    p=argparse.ArgumentParser()
    for k,d in (("input","/input"),("work","/app/work"),("output","/app/output"),("plan",None),("bind",None)):
        p.add_argument("--"+k,type=Path,default=d)
    p.add_argument("--inspect",action="store_true")
    a=p.parse_args()
    if a.inspect:
        from planner import propose
        plan,notes,inv=propose(a.input.resolve(),read(a.input/"case.json"))
        write(a.work/"inventory.json",inv)
        write(a.work/"proposed.json",plan)
        print(json.dumps({"draft":plan,"review":notes,"keys":inv["candidate_fields_review_against_task"]},ensure_ascii=False))
        return 0
    result=deliver(a.input,a.work,a.output,read(a.plan) if a.plan else None,read(a.bind) if a.bind else None)
    print(json.dumps(result,ensure_ascii=False))
    return 2 if result["issues"] else 0


if __name__=="__main__":
    try:
        sys.exit(cli())
    except Exception as e:
        print(json.dumps({"check":"BLOCKED","error":str(e)},ensure_ascii=False),file=sys.stderr)
        sys.exit(2)
