"""Run a prespecified question on endpoint-specific complete cases."""
import math
import numpy as np
import pandas as pd
from scipy import stats as st
from data import Stop
from estimates import summary, shape, outliers, contrast, omnibus, pairs
from association import binary, correlation, model


def analyze(d, meta, a, conf, res, rng):
    alpha = conf.get("alpha",.05)
    reps = conf.get("reps",2000)
    warn = res["warnings"]
    kind,y,g = a["kind"],a["y"],a.get("group")
    paired = kind in ("paired","mcnemar")
    cat = kind in ("binary","mcnemar") or (kind=="describe" and meta.get(y,{}).get("type")=="category")
    if g and kind in ("correlation","ols","logit"):
        raise Stop("Explicitly split data for stratified association models")
    if not paired and "id" in a:
        raise Stop("Specify independent IDs in the key, or choose a paired design")
    if "min_effect" in a and not (float(a["min_effect"]) > 0):
        raise Stop("Practical difference threshold must be positive")
    cols = [y]+([g] if g else [])+([a["id"]] if paired else [])
    if kind=="correlation":
        cols += [a["x"]]
    elif kind in ("ols","logit"):
        cols += a["predictors"]
    elif kind not in ("describe","independent","paired","binary","mcnemar"):
        raise Stop("Unrecognized analysis kind", "NOT_APPLICABLE")
    if len(set(cols)) != len(cols) or not all(c in d for c in cols):
        raise Stop(f"Check required columns {cols}")
    if any(meta[c]["type"]!="numeric" for c in cols if c not in (g,a.get("id")) and
           not (c==y and (cat or kind=="logit"))):
        raise Stop("Numeric fields required; check dictionary")
    if (cat or kind=="logit") and meta[y]["type"]!="category":
        raise Stop("Declare categorical outcome")
    if kind!="describe" and not a.get("basis"):
        raise Stop("Document design, independence and source before testing")
    if kind in ("independent","paired","binary","mcnemar") and not g:
        raise Stop("Group field required")
    if g and meta[g]["type"]!="category":
        raise Stop("Define levels as categories before group comparison")
    res.update(fields={c:meta[c] for c in cols}, unit=meta[y]["unit"], input_n=len(d))
    frame=d[cols].dropna().copy()
    groups=([str(v) for v in a.get("order",[])] or sorted(d[g].dropna().unique())) if g else ["all"]
    if g and (len(set(groups))!=len(groups) or set(groups)!=set(d[g].dropna().unique())):
        raise Stop("Group order must cover all observed levels exactly once")
    res.update(groups=groups, excluded_rows=d.index.difference(frame.index).tolist())
    if paired:
        idx=a["id"]
        if frame.duplicated([idx,g]).any():
            raise Stop("Multiple values per subject and condition; resolve replicates first")
        wide=frame.pivot(index=idx,columns=g,values=y).reindex(columns=groups).dropna()
        frame=frame[frame[idx].isin(wide.index)].sort_values(idx)
        res.update(n_pairs=len(wide),excluded_rows=d.index.difference(frame.index).tolist())
    res.update(rows=frame.index.tolist(), n=len(frame))
    if len(frame)<len(d):
        warn.append(f"按本终点完整观测分析，排除 {len(d)-len(frame)} 行，缺失可能改变目标人群。")
    if not len(frame) or (g and set(groups)!=set(frame[g].unique())):
        raise Stop("Empty group or no complete cases", "INSUFFICIENT_DATA")
    if kind!="describe" and (cat or kind in ("paired","independent")) and len(groups)<2:
        raise Stop("Need at least two groups", "INSUFFICIENT_DATA")
    samples=[frame.loc[frame[g]==v] if g else frame for v in groups]
    if cat or kind=="logit":
        res["frequencies"]=[dict(group=v, counts=f[y].value_counts().to_dict(),
                                proportions=f[y].value_counts(normalize=True).to_dict()) for v,f in zip(groups,samples)]
    else:
        xs=[f[y].to_numpy(float) for f in samples]
        res["descriptive"]={}
        flags=[]
        for name,x,f in zip(groups,xs,samples):
            s=summary(x,int((d[g]==name).sum()) if g else len(d),alpha)
            mask,bounds=outliers(x,a.get("outliers","iqr"))
            s.update(bounds=bounds, flagged=f.index[mask].tolist(), normality=shape(x))
            flags.append(mask)
            res["descriptive"][name]=s
        if any(f.any() for f in flags):
            warn.append("候选异常值保留在主分析中，核查单位、录入和测量条件。")
    if kind=="describe":
        return frame
    if (len(d)-len(frame))/len(d) > conf.get("stop_missing",.5):
        raise Stop("Excessive missingness; descriptive only. Review selection before inference", "INSUFFICIENT_DATA")
    checks=res["assumptions"]
    checks["design_source"]=a["basis"]
    if cat:
        res["tests"].append(binary(frame,a,groups,alpha))
        checks["rule"]="Exact for small expected cells or paired discordance"
    elif kind in ("ols","logit"):
        tests, diagnostics=model(frame,a,alpha)
        checks.update(diagnostics)
        res["tests"].extend(tests)
    elif kind=="correlation":
        checks.update(x_summary=summary(frame[a["x"]].to_numpy(float),len(d),alpha),
                      x_normality=shape(frame[a["x"]].to_numpy(float)))
        res["tests"].append(correlation(frame,a["x"],y,a["method"],rng,alpha,reps))
        warn.append("检查散点图的趋势、影响点和混杂。相关不支持因果推断。")
    else:
        k=len(groups)
        if min(map(len,xs))<2:
            raise Stop("Insufficient sample per group", "INSUFFICIENT_DATA")
        if paired:
            checks["differences"]=[dict(direction=[groups[i],groups[j]],normality=shape(xs[i]-xs[j]))
                                   for i,j in pairs(groups)]
            checks["variance"]="Paired; review difference symmetry and subject independence"
        else:
            z=[np.abs(x-np.median(x)) for x in xs]
            if any(np.ptp(v)>0 for v in z):
                lv=st.levene(*xs,center="median")
                checks["variance"]=dict(test="Brown-Forsythe median Levene",statistic=lv.statistic,p=lv.pvalue)
            else:
                checks["variance"]="No variation in absolute deviations"
        method=a.get("method","auto")
        if method not in ("auto","welch","rank","pooled","paired_t"):
            raise Stop("Unknown method")
        if (paired and method in ("welch","pooled")) or (not paired and method=="paired_t"):
            raise Stop("Method conflicts with design")
        if method=="auto":
            if a.get("estimand")=="rank":
                method="rank"
            elif a.get("estimand")=="mean":
                method="paired_t" if paired else "welch"
            else:
                raise Stop("Prespecify mean or rank estimand")
        if a.get("estimand") and a["estimand"]!=("rank" if method=="rank" else "mean"):
            raise Stop("Method and estimand disagree")
        normals=([r["normality"] for r in checks["differences"]] if paired else
                 [s["normality"] for s in res["descriptive"].values()])
        if any(r.get("p",0)<alpha for r in normals):
            warn.append("分布诊断提示偏离正态或无法检验，检查图形与估计目标，不按 p 值切换检验。")
        if min(map(len,xs)) < 10:
            warn.append("小样本下分布诊断功效有限，近似推断和重采样区间可能不稳。")
        if method=="rank":
            warn.append("秩检验针对分布或配对差的对称位置。形状不同时不能直接解读为中位数差。")
            if k>2 and min(map(len,xs))<5:
                warn.append("每组不足5个单位，秩检验卡方近似可能不可靠，考虑置换复核。")
        if method=="pooled" and isinstance(checks["variance"],dict) and checks["variance"]["p"]<alpha:
            raise Stop("Variance diagnostic conflicts with pooled assumption; review Welch")
        checks.update(selected=method,reason="Preserve target and pairing. "+a["basis"])
        if k>2:
            overall=omnibus(xs,method,paired,rng,alpha,reps)
            res["tests"].append(dict(overall,direction=groups,role="omnibus"))
        if k==2 or a.get("pairwise",False):
            if k>20:
                raise Stop("Prespecify a smaller family of contrasts")
            for i,j in pairs(groups):
                t=contrast([xs[i],xs[j]],method,paired,rng,alpha,reps)
                res["tests"].append(dict(t,direction=[groups[i],groups[j]],role="contrast",
                                         n=[len(xs[i]),len(xs[j])]))
        # Only a sensitivity check; it never replaces the primary analysis.
        if any(mask.any() for mask in flags):
            masks=[np.logical_or.reduce(flags)]*k if paired else flags
            trimmed=[x[~mask] for x,mask in zip(xs,masks)]
            try:
                fun=contrast if k==2 else omnibus
                t=fun(trimmed,method,paired,rng,alpha,reps)
                alternatives=[dict(t,direction=res["tests"][0]["direction"])]
                if k>2 and a.get("pairwise",False):
                    for i,j in pairs(groups):
                        alt=contrast([trimmed[i],trimmed[j]],method,paired,rng,alpha,reps)
                        alternatives.append(dict(alt,direction=[groups[i],groups[j]],
                                                 n=[len(trimmed[i]),len(trimmed[j])]))
                res["sensitivity"]=dict(t,n=list(map(len,trimmed)),rule="exclude flagged rows (whole pairs)",
                    tests=alternatives,excluded=[int(v) for f,m in zip(samples,masks) for v in f.index[m]],
                    raw_threshold_changed=bool((t["p"]<=alpha)!=(res["tests"][0]["p"]<=alpha)))
                if res["sensitivity"]["raw_threshold_changed"]:
                    warn.append("敏感性分析跨越未校正显著性阈值，主结论对处理方式敏感。")
            except Stop as e:
                res["sensitivity"]=dict(unavailable=str(e))
                warn.append("排除候选点后无法完整复算原比较家族，敏感性未确定。")
    for t in res["tests"]:
        if any(not math.isfinite(t[k]) for k in ("statistic","estimate","p")):
            raise Stop("Nonfinite statistic", "NOT_APPLICABLE")
        if t["ci"] is None:
            warn.append("重采样区间退化或有效抽样不足，无法可靠估计区间。")
    return frame
