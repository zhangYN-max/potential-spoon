"""Reject unimplemented instructions before analysis. Work in explicit source units."""
import math
import re
import sqlite3
import numpy as np
import pandas as pd

TOP = "case_id input header has_header encoding sep sheet pointer key expected_rows sha256 sql params table compare dictionary missing export figures".split()
PLOT = ("id kind x y row group columns wide measure low high pair facet order row_order facet_order date goal "
        "method test comparisons assumptions show_p error interval_label aggregate log_x log_y bins limits cmap "
        "annotate flag_iqr palette ncols legend title note rationale export filter where experimental_unit "
        "unit_reduce fit").split() + [a+b for a in ("x","y","row","color") for b in ("unit","label")]
EXPORT = "formats dpi width_mm height_mm font min_pt editable_svg previews".split()
COLUMN = "label unit missing range exclude_outside levels role description type".split()


def allowed(opts, keys, place):
    bad = set(opts)-set(keys)
    if bad:
        raise ValueError("Unsupported "+place+" keys, translate explicitly: "+str(sorted(bad)))


def validate(spec, f, df):
    allowed(spec, TOP, "plan")
    allowed(f, PLOT, "panel")
    allowed(spec.get("export", {}), EXPORT, "export")
    allowed(f.get("export", {}), EXPORT, "panel export")
    dic = spec.get("dictionary", {})
    for col, opts in dic.items():
        allowed(opts, COLUMN, "dictionary "+col)
        if col not in df:
            raise KeyError("Dictionary field not in selection: "+col)
    kind = f["kind"]
    if f.get("fit") and (kind != "scatter" or f["fit"]!="ols" or any(f.get(k) for k in ("date","log_x","log_y"))):
        raise ValueError("fit=ols only on numeric linear scatter axes")
    if f.get("method") and (kind not in ("scatter","correlation") or f["method"] not in ("pearson","spearman")):
        raise ValueError("method requires Pearson or Spearman on numeric pairs")
    if f.get("aggregate") and (kind!="line" or f["aggregate"]!="mean"):
        raise ValueError("Only aggregate=mean on line is supported")
    if f.get("show_p") and not f.get("test"):
        raise ValueError("show_p requires test and assumptions")
    if f.get("unit_reduce") and not f.get("experimental_unit"):
        raise ValueError("Set experimental_unit before reducing")
    if f.get("wide") and kind not in ("mean","box","bar"):
        raise ValueError("Use wide for group comparisons")
    for name in ("order","facet_order","row_order"):
        if name in f:
            f[name] = list(map(str, f[name]))
    if f.get("comparisons"):
        f["comparisons"] = [list(map(str,p)) for p in f["comparisons"]]
    if kind=="correlation":
        if f.get("limits", [-1,1]) != [-1,1]:
            raise ValueError("Correlation requires full domain [-1,1]")
        for c in f["columns"]:
            rule = dic.get(c, {})
            role = str(rule.get("role",rule.get("type",""))).lower()
            categorical = role in ("class","category","categorical","label","id","nominal","identifier","类别","标识") or rule.get("levels")
            obvious = re.search(r"(^|[ _.-])(id|class|cls|label|species|category|cultivar|编号|类别)($|[ _.-])",c,re.I)
            if c==spec.get("key") or categorical or (obvious and role not in ("measure","continuous")):
                raise ValueError("Identifier/nominal field is not a quantitative feature: "+c)
    bindings = {"x":f.get("x"), "y":f.get("y")}
    if kind=="hist":
        bindings = {"x":f.get("y")}
    if kind in ("box","bar","mean"):
        bindings["x"]=f.get("group")
    if kind=="heatmap":
        bindings={"color":f["y"],"x":f["x"],"row":f["row"]}
    if f.get("wide"):
        units = {dic.get(c,{}).get("unit") for c in f["wide"]}
        if len(units)>1:
            raise ValueError("Harmonize wide units with an explicit conversion before plotting")
        bindings["y"] = f["wide"][0]
    for axis,c in bindings.items():
        unit = dic.get(c,{}).get("unit")
        if unit:
            if f.get(axis+"unit", unit)!=unit or (axis+"label" in f and not re.search(
                    r"(?<![A-Za-z])"+re.escape(str(unit))+r"(?![A-Za-z])", f[axis+"label"])):
                raise ValueError("Unit conflict for "+str(c)+". Include exact source unit or supply audited conversion")
            f[axis+"unit"]=unit
    for k in ("low","high"):
        if f.get(k) and dic.get(f[k],{}).get("unit",f.get("yunit"))!=f.get("yunit"):
            raise ValueError("Interval and center must share units")


def selection(d, f, note, spec):
    """Conjunction. Exact string equality preserves leading zeros. Ranges use finite floats."""
    rules = [{"field":k, "op":"in" if isinstance(v,list) else "eq","value":v} for k,v in f.get("filter",{}).items()]
    for rule in rules + f.get("where",[]):
        if set(rule)!={"field","op","value"}:
            raise ValueError("where expects field, op, value")
        c,op,v = (rule[k] for k in ("field","op","value"))
        s = d[c].astype(str).str.strip()
        if op in ("eq","ne","in","not_in"):
            if op in ("in","not_in") and not isinstance(v,list):
                raise ValueError("Membership needs an array")
            matched=s.isin(list(map(str,v))) if op in ("in","not_in") else s.eq(str(v))
            if op in ("ne","not_in"):
                matched=~matched
        elif op in ("gt","ge","lt","le"):
            x=pd.to_numeric(s,errors="coerce")
            if not math.isfinite(float(v)):
                raise ValueError("Invalid threshold")
            matched=np.isfinite(x)&getattr(x,op)(float(v))
        else:
            raise ValueError("Unsupported predicate "+op)
        sentinels=list(spec.get("missing",[]))+list(spec.get("dictionary",{}).get(c,{}).get("missing",[]))
        present=d[c].notna() & s.ne("") & ~s.isin(list(map(str,sentinels)))
        note(~(matched & present),c,"selection "+str(rule),"exclude_this_panel",d[c])


def reduce_units(d, f):
    unit = f.get("experimental_unit")
    if not unit or d.empty:
        return d
    if f["kind"] not in ("box","bar","mean"):
        raise ValueError("Experimental unit reduction supports group comparisons only")
    if f.get("pair") and f["pair"]!=unit:
        raise ValueError("Paired ID must match experimental_unit")
    keys = [c for c in (f.get("facet"),f["group"],unit) if c]
    if f.get("test") and not f.get("pair") and d.groupby(unit)[f["group"]].nunique().max()>1:
        raise ValueError("Units cross groups. Independent contrasts are invalid")
    if f.get("unit_reduce") not in ("mean",None):
        raise ValueError("Only explicit within-unit mean reduction supported")
    if d.duplicated(keys).any() and f.get("unit_reduce")!="mean":
        raise ValueError("Repeated unit, specify justified unit_reduce=mean or revise design")
    rows=[]
    for _,g in d.groupby(keys,sort=False):
        item={k:g[k].iloc[0] for k in dict.fromkeys(keys+["__svrow","__svfield"])}
        item.update(__svmembers=",".join(map(str,g["__svrow"])), __svreplicates=len(g))
        item[f["y"]]=math.fsum(g[f["y"]])/len(g)
        rows.append(item)
    return pd.DataFrame(rows)


def triangulate(d,f,summaries):
    """Independent SQLite grouping and Python fsum on cleaned, labeled observational units."""
    keys=[f.get("facet"),f.get("group"), f.get("x") if f["kind"]=="line" else None]
    if f["kind"] in ("heatmap","correlation"):
        return []
    buckets={}
    for vals in zip(*[d[k] if k else [""]*len(d) for k in keys],d[f["y"]]):
        buckets.setdefault(tuple(map(str,vals[:3])),[]).append(float(vals[-1]))
    db=sqlite3.connect(":memory:")
    db.execute("create table obs(f text,g text,x text,y real)")
    db.executemany("insert into obs values(?,?,?,?)", ((*k,v) for k,a in buckets.items() for v in a))
    checks=[]
    for facet,g,x,n,mu in db.execute("select f,g,x,count(*),avg(y) from obs group by f,g,x"):
        a=buckets[facet,g,x]
        target=next(s for s in summaries.values() if str(s["facet"] if s["facet"] is not None else "")==facet)["groups"][g]
        if f["kind"]=="line":
            target=next(t for t in target if t["x"]==x)
        if f["kind"]=="scatter":
            target=target["y"]
        py=math.fsum(a)/len(a)
        ok=n==len(a)==target["n"] and all(math.isclose(py,z,rel_tol=1e-9,abs_tol=1e-10)
                                             for z in (mu,target.get("mean",py)))
        checks.append(dict(facet=facet,group=g,x=x,n=n,python_mean=py,sqlite_mean=mu,
                           plotted_summary=target.get("mean"),status="PASS" if ok else "FAIL"))
    db.close()
    return checks
