"""Offline planning. Only the operator-supplied plan may contain SQL or bindings."""
from pathlib import Path
import re
import pandas as pd
from case import read, inspect_case, fields
from source import obtain

TABLES={".csv",".tsv",".data",".xls",".xlsx",".xlsm",".jsonl"}
DB={".db",".sqlite",".sqlite3",".db3"}


def inside(root,name):
    p=(root/name).resolve()
    if not p.is_relative_to(root.resolve()) or not p.is_file():
        raise ValueError("Choose an existing file below the input root: "+str(name))
    return p


def dictionary(obj):
    if isinstance(obj,list):
        obj={str(x.get("name",x.get("field"))):x for x in obj if isinstance(x,dict)}
    if not isinstance(obj,dict):
        return {}
    if "columns" in obj and isinstance(obj["columns"],(dict,list)):
        return dictionary(obj["columns"])
    keys={"label","unit","range","levels","missing","role","type","description","exclude_outside"}
    return {k:({a:b for a,b in v.items() if a in keys} if isinstance(v,dict) else {"description":str(v)})
            for k,v in obj.items()}


def propose(root,case):
    inv=inspect_case(root/"case.json")
    txt=str(case.get("task",""))+" "+str(case.get("question",""))
    if (root/"task.md").exists():
        txt+=" "+(root/"task.md").read_text(encoding="utf-8-sig")
    files=list(inv["input_files"])
    dbs=[f for f in files if "tables" in inv["input_files"][f]]
    tables=[f for f in files if Path(f).suffix.lower() in TABLES]
    notes=[]
    raw=case.get("dictionary",case.get("data_dictionary",{}))
    for name in files:
        if Path(name).name.lower() in ("dictionary.json","data_dictionary.json"):
            raw=read(inside(root,name))
    dic=dictionary(raw)
    plan={}
    source=case.get("input",case.get("data_file"))
    if isinstance(source,dict):
        source=source.get("path",source.get("file"))
    if isinstance(source,str) and source in files:
        plan["input"]=source
    elif tables or dbs:
        prefer_db=bool(re.search(r"\bSQL(?:ite)?\b|查询|数据库",txt,re.I))
        choices=dbs if (prefer_db and dbs) or not tables else tables
        plan["input"]=choices[0]
        if len(tables)+len(dbs)>1:
            notes.append("Multiple sources. Confirm primary, comparison, version, join and query requirements.")
    else:
        for k in ("rows","records","data","observations","input"):
            val=case.get(k)
            if isinstance(val,list) and val and isinstance(val[0],(dict,list)):
                plan.update(input="case.json",pointer="/"+k)
                break
            if isinstance(val,dict) and isinstance(val.get("rows"),list):
                plan.update(input="case.json",pointer="/"+k+"/rows")
                if val.get("columns"):
                    plan["header"]=val["columns"]
                break
    if not plan:
        return {},["No unambiguous primary table. Inspect the inventory, specify input and pointer/table."],inv
    name=plan["input"]
    if name in dbs:
        choices=list(inv["input_files"][name]["tables"])
        if not choices:
            return plan,["No accessible SQL tables"],inv
        plan["table"]=case.get("table",choices[0])
        if len(choices)>1:
            notes.append("Confirm SQL table or supply a keyed SELECT with stable order.")
    for k in ("header","key","has_header","sheet","missing","expected_rows","sep"):
        if k in case:
            plan[k]=case[k]
    try:
        df,meta=obtain(inside(root,name),plan)
    except Exception as e:
        return plan,["Source needs review: "+str(e)],inv
    inv["selected_source"]=meta
    if meta.get("inferred_headerless"):
        notes.append("First record retained. Supply header in source order from dictionary.")
    if set(dic)-set(df):
        notes.append("Unmatched dictionary fields: "+str(sorted(set(dic)-set(df))))
    plan["dictionary"]={k:v for k,v in dic.items() if k in df}
    numeric=[]
    categories=[]
    for k in df:
        v=df[k].astype(str).str.strip()
        rule=dic.get(k,{})
        role=str(rule.get("role",rule.get("type",""))).lower()
        if k==plan.get("key") or role in ("id","identifier") or re.search(r"(^|_)id$|编号",k,re.I):
            continue
        if rule.get("levels") or role in ("class","category","nominal","categorical") or re.search(
            r"(^|[ _])(class|species|label|category|group|cls|组别|类别)($|[ _])",k,re.I):
            categories.append(k)
        elif pd.to_numeric(v,errors="coerce").notna().mean()>=.65:
            numeric.append(k)
        elif v.nunique()<=12:
            categories.append(k)
    inv["candidate_measures"]=numeric
    inv["candidate_groups"]=categories
    supplied=case.get("figures",case.get("plots"))
    if isinstance(supplied,list) and supplied and all(isinstance(v,dict) for v in supplied):
        plan["figures"]=supplied
    else:
        notes.append("Draft from task cues. Confirm fields, units, populations, analysis and required outputs in --plan.")
        mentioned=sorted((k for k in numeric if k.lower() in txt.lower()),key=lambda k:txt.lower().find(k.lower()))
        candidates=mentioned+[k for k in numeric if k not in mentioned]
        if not candidates:
            return plan,notes+["Specify a numeric measure and parsing rules."],inv
        group=case.get("group") or next((k for k in categories if df[k].nunique()<=8),None)
        scatter=re.search("散点|scatter|regression|回归",txt,re.I)
        if re.search("correlation matrix|相关矩阵|相关性热|相关系数矩阵",txt,re.I):
            f={"kind":"correlation","columns":numeric,"method":"spearman" if "spearman" in txt.lower() else "pearson"}
        elif (scatter or case.get("x")) and len(candidates)>1:
            f={"kind":"scatter","x":case.get("x",candidates[0]),"y":case.get("y",candidates[1])}
        else:
            kind="hist" if re.search("直方|histogram",txt,re.I) else "mean" if re.search("均值|mean|平均",txt,re.I) else "box" if group else "hist"
            f={"kind":kind,"y":case.get("y",candidates[0])}
            if kind=="mean" and re.search(r"95%.*(CI|interval|置信)",txt,re.I):
                f["error"]="ci95"
        if group and f["kind"]!="correlation":
            f["group"]=group
        if re.search(r"repeated|technical|replicate|per independent|重复|独立样本",txt,re.I):
            notes.append("Check independent units, repeated readings, missing units and averaging rule before using n.")
        if re.search(r"where|筛选|仅|exclude|excluding|exclusion|阶段|phase",txt,re.I):
            notes.append("Check all selection predicates. The draft has not applied any filters.")
        plan["figures"]=[f]
    if isinstance(case.get("export"),dict):
        plan["export"]=case["export"]
    return plan,notes,inv
