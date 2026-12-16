"""StatGuard 1.0: one input and one or more prespecified analyses per invocation."""
import argparse
import importlib.metadata
import json
import platform
import shutil
import sqlite3
import sys
import warnings
from pathlib import Path
from datetime import datetime,timezone
from contract import read
from data import digest, load, clean, compare, Stop
from analysis import analyze
from estimates import adjust, summary, outliers
from report import save, normalize, plot, render
import pandas as pd
import numpy as np


def inventory(out):
    return {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
            if p.is_file() and p!=out/"manifest.json"}


def run(args):
    out=Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise ValueError("Choose an empty output directory; previous evidence preserved")
    for sub in ["source","code","data","statistics","figures","evidence"]:
        (out/sub).mkdir(parents=True,exist_ok=True)
    result=dict(case_id=args.case_id or "unassigned",status="PARTIAL",analyses=[],warnings=[],
                sources={},version="1.0.0")
    log=out/"evidence/execution.jsonl"
    def event(step,**kw):
        with log.open("a",encoding="utf8") as stream:
            print(json.dumps(normalize(dict(time=datetime.now(timezone.utc).isoformat(),step=step,**kw)),
                             ensure_ascii=False),file=stream)
    def snapshot():
        result["uncertainty"]=list(result["warnings"])+[w for r in result["analyses"] for w in r["warnings"]]
        if "quality" in result:
            result["changes"]={"record_log":"data/audit.csv","rules":"evidence/rules.json",
                               "excluded":result["quality"]["excluded"],"kept":result["quality"]["retained"]}
        save(out/"result.json",result)
        (out/"report.md").write_text(render(normalize(result)),encoding="utf8")
    event("start")
    snapshot()
    try:
        base=Path(__file__).resolve().parent
        for p in base.glob("*.py"):
            shutil.copyfile(p,out/"code"/p.name)
        schemas=base.parent/"schemas"
        if schemas.is_dir():
            shutil.copytree(schemas,out/"schemas")
        env=dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,platform=platform.system(),packages={})
        for pkg in ("numpy","scipy","pandas","statsmodels","openpyxl","matplotlib","jsonschema"):
            try:
                env["packages"][pkg]=importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                pass
        save(out/"evidence/environment.json",env)
        original_names={}
        def copy(path,target):
            if not path or not Path(path).is_file():
                raise Stop(f"Input unavailable: {target}","MISSING_INPUT")
            target=out/"source"/target
            shutil.copyfile(path,target)
            original_names[target.name]=Path(path).name
            result["sources"][target.name]=dict(snapshot="source/"+target.name,sha256=digest(target))
            save(out/"evidence/original_names.json",original_names)
            return target
        config_file=copy(args.config,"config.json")
        conf=read(config_file)
        result.update(case_id=args.case_id or conf.get("case_id") or "unassigned",
                      alpha=conf.get("alpha",.05),seed=args.seed if args.seed is not None else conf.get("seed",42))
        if result["case_id"]=="unassigned":
            raise Stop("Provide case_id","MISSING_INPUT")
        if schemas.is_dir() and "jsonschema" in env["packages"]:
            import jsonschema
            try:
                jsonschema.validate(conf,read(schemas/"config.schema.json"))
            except jsonschema.ValidationError as error:
                raise Stop(f"Plan {error.json_path}: {error.message}") from error
        if not 0<result["alpha"]<1 or not 200<=conf.get("reps",2000)<=50000 or not (
                0<=conf.get("warn_missing",.2)<=conf.get("stop_missing",.5)<=1):
            raise Stop("Invalid thresholds, alpha or resampling budget")
        dictionary=load(copy(args.dictionary,"dictionary.csv"),{}, {})
        filename="input"+Path(args.input).suffix
        source=copy(args.input,filename)
        result["input_sha256"]=digest(source)
        evidence=result["input"]={}
        raw=load(source,conf,evidence)
        raw.to_csv(out/"data/raw.csv",index=False)
        event("read",rows=len(raw),digest=digest(source))
        if args.reference:
            ref=copy(args.reference,"reference"+Path(args.reference).suffix)
            spec=conf["reference"]
            er=result["reference"]={}
            other=load(ref,spec,er)
            other.to_csv(out/"data/reference.csv",index=False)
            match=compare(raw,other,spec["mapping"],set(dictionary.field[dictionary.type=="numeric"]))
            er.update(match)
            if not match["matches"]:
                raise Stop("Data sources differ. Check units, query, joins, NULL and duplicate counts.")
        elif "reference" in conf:
            raise Stop("Supply --reference for configured cross-check","MISSING_INPUT")
        data,meta,audit,qc=clean(raw,dictionary,conf,result["warnings"])
        result["quality"]=qc
        data.to_csv(out/"data/clean.csv")
        pd.DataFrame(audit,columns=["row","field","raw","rule","action"]).to_csv(out/"data/audit.csv",index=False)
        pd.DataFrame(qc["profile"]).to_csv(out/"data/profile.csv",index=False)
        overview=[]
        for col,m in meta.items():
            v=data[col].dropna()
            entry=dict(field=col,unit=m["unit"],n=len(v),total=len(data),unavailable=len(data)-len(v))
            if m["type"]=="numeric":
                x=v.to_numpy(float)
                mask,bounds=outliers(x,"iqr")
                entry.update(summary(x,len(data),result["alpha"]),iqr_fences=bounds,
                             iqr_candidates=v.index[mask].tolist())
            if m["type"]=="category":
                entry.update(counts=v.value_counts().to_dict(),fractions=v.value_counts(normalize=True).to_dict())
            overview.append(entry)
        save(out/"statistics/overview.json",overview)
        event("clean",retained=len(data),excluded=qc["excluded"])
        save(out/"evidence/rules.json",dict(dictionary=meta,plan=conf))
        snapshot()
        if data.empty:
            raise Stop("No usable records","INSUFFICIENT_DATA")
        if not conf.get("analyses"):
            raise Stop("Specify analyses","MISSING_INPUT")
        families={}
        incomplete=set()
        for i,a in enumerate(conf["analyses"],1):
            aid=f"A{i:03}"
            family=a.get("family","primary")
            row=dict(id=aid,question=a.get("question",a.get("kind","?")),y=a.get("y","?"),
                     status="PARTIAL",warnings=[],assumptions={},tests=[],plan=a)
            result["analyses"].append(row)
            try:
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    f=analyze(data,meta,a,conf,row,np.random.default_rng(result["seed"]+i))
                    f.to_csv(out/f"statistics/{aid}.csv")
                    if conf.get("plots",True):
                        try:
                            plot(f,a,row,out/f"figures/{aid}.png",result["seed"])
                        except Exception as e:
                            row["warnings"].append(f"Plot failed: {type(e).__name__}: {e}")
                            row["plot_failed"]=True
                    row["warnings"].extend(sorted({str(w.message) for w in caught}))
                if any("missing from font" in s for s in row["warnings"]):
                    row["plot_failed"]=True
                for j,t in enumerate(row["tests"],1):
                    t.update(claim=f"{aid}-C{j:02}",evidence=f"statistics/{aid}.csv")
                    if "min_effect" in a and t["effect"]=="mean difference" and t["ci"]:
                        cutoff=float(a["min_effect"])
                        l,h=t["ci"]
                        t["interpretation"]=f"实际阈值 ±{cutoff:g} {row['unit']}。" + (
                            "区间整体越过实际阈值。" if l>cutoff or h < -cutoff else
                            "区间完全落在阈值内，仍需核对等效性设计。" if l > -cutoff and h < cutoff else
                            "区间触及或跨越实际阈值，实践意义未确定。")
                families.setdefault(family,[]).extend(row["tests"])
                row["status"]="PARTIAL" if row.get("plot_failed") or any(t["ci"] is None for t in row["tests"]) else "SUCCESS"
            except Exception as e:
                row.update(status=e.status if isinstance(e,Stop) else "EXECUTION_ERROR",tests=[])
                row["warnings"].append(f"{type(e).__name__}: {e}")
                incomplete.add(family)
            event("analysis",id=aid,status=row["status"],warnings=row["warnings"])
            # Publish only completed analyses after family correction; no interim significance claims.
        for family,tests in families.items():
            adjust(tests,conf.get("adjust","holm"),result["alpha"],family)
            if tests and family in incomplete:
                result["warnings"].append(f"{family} 存在未完成检验，校正仅覆盖可计算项，不作确认性声明。")
                for t in tests:
                    t.update(reject=None,interpretation="未完成计划家族，推断待核。")
        for row in result["analyses"]:
            # Vary one endpoint's flagged records at a time. Preserve every other test in the family.
            sensitivity=row.get("sensitivity",{})
            if not sensitivity.get("tests") or not row["tests"]:
                continue
            family=row["tests"][0]["family"]
            replacements={t["claim"]:dict(alt,claim=t["claim"]) for t,alt in
                          zip(row["tests"],sensitivity["tests"],strict=True)}
            repeat=[replacements.get(t["claim"],dict(t)) for t in families[family]]
            adjust(repeat,conf.get("adjust","holm"),result["alpha"],family)
            sensitivity["tests"]=list(replacements.values())
            for main,alt in zip(row["tests"],sensitivity["tests"]):
                alt["changed"]=None
                if family in incomplete:
                    alt["reject"]=None
                else:
                    alt["changed"]=main["reject"]!=alt["reject"]
                    if alt["changed"]:
                        row["warnings"].append(f"{main['claim']} 排除候选异常后校正结论改变，主分析保留，须审查来源。")
                alt["sign_flip"]=bool(main["estimate"]*alt["estimate"]<0)
                if alt["sign_flip"]:
                    row["warnings"].append(f"{main['claim']} 效应方向翻转。")
        states=set(r["status"] for r in result["analyses"])
        result["status"]=next(iter(states)) if len(states)==1 else "PARTIAL"
        save(out/"statistics/tests.json",[t for r in result["analyses"] for t in r["tests"]])
        save(out/"evidence/decisions.json",[dict(id=r["id"],plan=r["plan"],assumptions=r["assumptions"],
             warnings=r["warnings"],excluded=r.get("excluded_rows")) for r in result["analyses"]])
        argv=["--input","source/"+filename,"--dictionary","source/dictionary.csv","--config","source/config.json",
              "--seed",str(result["seed"])]
        if args.case_id:
            argv.extend(["--case-id",args.case_id])
        if args.reference:
            argv.extend(["--reference","source/"+ref.name])
        save(out/"evidence/argv.json",argv)
        (out/"reproduce.py").write_text(
            "from pathlib import Path\nimport json,sys,subprocess\n"
            "base=Path(__file__).resolve().parent\n"
            "args=json.loads((base/'evidence/argv.json').read_text(encoding='utf8'))\n"
            "subprocess.run([sys.executable,'-B','code/run_analysis.py',*args,'--output',sys.argv[1]],cwd=base,check=True)\n",
            encoding="utf8")
    except Exception as e:
        result["status"]=e.status if isinstance(e,Stop) else "EXECUTION_ERROR"
        result["warnings"].append(f"{type(e).__name__}: {e}")
        for row in result["analyses"]:
            if any("reject" not in t for t in row["tests"]):
                row.update(tests=[],status="PARTIAL")
                row["warnings"].append("Incomplete inference; inspect the plan and rerun.")
    event("finish",status=result["status"],warnings=result["warnings"])
    snapshot()
    from validate import verify
    issues=verify(out,manifest=False)
    if issues:
        result.update(status="VALIDATION_FAILED")
        result["warnings"].extend(issues)
        snapshot()
    save(out/"evidence/validation.json",dict(consistency_errors=issues,analysis_status=result["status"]))
    save(out/"manifest.json",inventory(out))
    return normalize(result)


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("input","dictionary","config","output"):
        p.add_argument("--"+arg, required=True)
    p.add_argument("--reference")
    p.add_argument("--case-id")
    p.add_argument("--seed",type=int)
    return p


if __name__=="__main__":
    res=run(parser().parse_args())
    print(json.dumps(dict(case_id=res["case_id"],status=res["status"],warnings=res["warnings"],
          analyses=[(r["id"],r["status"]) for r in res["analyses"]]),ensure_ascii=False))
    sys.exit(0 if res["status"]=="SUCCESS" else 2)
