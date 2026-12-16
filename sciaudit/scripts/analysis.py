"""Explicit estimands, denominators and row sets. No method is selected by p-value."""

import math
import warnings

import numpy as np
import pandas as pd
from inputs import check_id, check_keys, require, save_csv
from scipy import stats


def value(x):
    if pd.isna(x):
        return None
    return x.item() if hasattr(x, "item") else x


def numbers(df, cols):
    require(df, cols)
    for c in cols:
        if not pd.api.types.is_numeric_dtype(df[c]):
            raise TypeError(f"declare columns.{c}.type=number first")


def summaries(df, config, plan):
    results, members = [], []
    for opt in config:
        check_keys(opt, "fields by", "summary")
        cols, by = opt["fields"], opt.get("by", [])
        if isinstance(by, str):
            by = [by]
        require(df, by)
        numbers(df, cols)
        if not cols:
            raise ValueError("empty summary.fields")
        splits = df.groupby(by, dropna=False, sort=True, observed=True) if by else [((), df)]
        for key, block in splits:
            key = key if isinstance(key, tuple) else (key,)
            labels = dict(zip(by, map(value, key)))
            for c in cols:
                x = block[c].dropna()
                n = len(x)
                rid = f"S{len(results) + 1:03d}"
                row = {
                    "id": rid,
                    "field": c,
                    "unit": plan["columns"][c].get("unit", ""),
                    "group": labels,
                    "total": len(block),
                    "n": n,
                    "missing": len(block) - n,
                    "sum": None,
                    "mean": None,
                    "sd": None,
                    "se": None,
                    "min": None,
                    "q1": None,
                    "median": None,
                    "q3": None,
                    "max": None,
                    "iqr": None,
                    "mean_ci95": None,
                }
                if n:
                    q1, med, q3 = x.quantile([0.25, 0.5, 0.75], interpolation="linear")
                    row.update(
                        sum=float(x.sum()),
                        mean=float(x.mean()),
                        min=float(x.min()),
                        max=float(x.max()),
                        q1=q1,
                        median=med,
                        q3=q3,
                        iqr=q3 - q1,
                    )
                if n > 1:
                    se = float(x.std(ddof=1) / math.sqrt(n))
                    row.update(sd=float(x.std(ddof=1)), se=se)
                    if plan.get("independent_rows") is True and se > 0:
                        h = stats.t.ppf(0.975, n - 1) * se
                        row["mean_ci95"] = [row["mean"] - h, row["mean"] + h]
                results.append(row)
                members.extend([rid, r, int(pd.notna(v))] for r, v in zip(block["__rid"], block[c]))
    return results, members


def contrasts(df, options, used, note):
    results, members = [], []
    for opt in options:
        name = check_id(opt["id"])
        if name in used:
            raise ValueError("duplicate result id")
        used.add(name)
        item = {"id": name, "request": opt}
        results.append(item)
        try:
            check_keys(opt, "id y group levels metric", "contrast")
            y, g = opt["y"], opt["group"]
            numbers(df, [y])
            first, second = opt["levels"]
            if first == second:
                raise ValueError("need distinct ordered levels")
            metric = opt.get("metric", "difference")
            if metric not in ("difference", "ratio"):
                raise ValueError("metric must be difference or ratio")
            groups = [df[df[g].eq(lev) & df[y].notna()] for lev in (first, second)]
            if any(d.empty for d in groups):
                raise ValueError("group missing or no valid observations")
            a, b = [float(d[y].mean()) for d in groups]
            item.update(metric=metric, n=[len(d) for d in groups], means=[a, b])
            if metric == "ratio" and b == 0:
                raise ValueError("undefined mean ratio: zero denominator")
            result = a - b if metric == "difference" else a / b
            if not math.isfinite(result):
                raise ValueError("nonfinite contrast")
            item.update(value=result)
            members.extend([name, rid, 1] for d in groups for rid in d["__rid"])
        except Exception as exc:
            item.update(status="unresolved", error=str(exc))
            note("unresolved", f"{name}: {exc}")
    return results, members


def diagnostics(arr):
    out = {"n": len(arr), "mean": float(np.mean(arr)), "sd": float(np.std(arr, ddof=1))}
    if 3 <= len(arr) <= 5000 and np.ptp(arr) > 0:
        out["shapiro_p"] = float(stats.shapiro(arr).pvalue)
    return out


def inference(df, t):
    check_keys(t, "id method x y group levels pair independent reason unit_id family", "test")
    method = t["method"]
    if t.get("independent") is not True or not t.get("reason"):
        raise ValueError("confirm independent units (pairs for paired designs) and state reason")
    if "unit_id" in t:
        units = df[t["unit_id"]]
        if units.isna().any() or (not t.get("pair") and units.duplicated().any()):
            raise ValueError("missing or repeated independent unit")
    y = t["y"]
    out = {
        "id": t["id"],
        "method": method,
        "request": t,
        "n_total": len(df),
        "sidedness": "two-sided or omnibus",
        "interval": None,
    }
    if method in ("pearson", "spearman", "linear", "fisher", "chi2"):
        x = t["x"]
        sub = df.dropna(subset=[x, y])
        if x == y or sub[x].nunique() < 2 or sub[y].nunique() < 2:
            raise ValueError("need two distinct nonconstant fields")
        if method in ("fisher", "chi2"):
            table = pd.crosstab(sub[x], sub[y])
            arr = table.values
            chi, p, dof, exp = stats.chi2_contingency(arr, correction=False)
            out.update(
                row_labels=list(map(value, table.index)),
                column_labels=list(map(value, table.columns)),
                observed=arr.tolist(),
                expected=exp.tolist(),
                min_expected=float(exp.min()),
            )
            if method == "fisher":
                if arr.shape != (2, 2):
                    raise ValueError("Fisher requires 2x2")
                odds, p = stats.fisher_exact(arr, alternative="two-sided")
                out.update(
                    statistic=odds if math.isfinite(odds) else None,
                    effect=odds if math.isfinite(odds) else None,
                    effect_name="odds ratio",
                    note="nonfinite odds ratio" if not math.isfinite(odds) else "",
                )
            else:
                if exp.min() < 5:
                    raise ValueError("sparse expected cells; reconsider exact methods")
                out.update(
                    statistic=chi,
                    df=dof,
                    effect=math.sqrt(chi / (len(sub) * (min(arr.shape) - 1))),
                    effect_name="Cramer's V",
                )
        else:
            numbers(sub, [x, y])
            a, b = (sub[c].to_numpy(float) for c in (x, y))
            if len(a) < 3:
                raise ValueError("need >=3 complete observations")
            if method == "linear":
                fit = stats.linregress(a, b)
                h = stats.t.ppf(0.975, len(a) - 2) * fit.stderr
                if fit.stderr == 0:
                    raise ValueError("zero residual standard error; inspect exact fit")
                p = fit.pvalue
                out.update(
                    statistic=fit.slope / fit.stderr,
                    effect=fit.slope,
                    interval=[fit.slope - h, fit.slope + h],
                    effect_name="OLS slope (y per x)",
                    intercept=fit.intercept,
                    r2=fit.rvalue**2,
                    stderr=fit.stderr,
                    df=len(a) - 2,
                )
            elif method == "pearson":
                fit = stats.pearsonr(a, b)
                p = fit.pvalue
                out.update(
                    statistic=fit.statistic,
                    effect=fit.statistic,
                    effect_name="Pearson r",
                    interval=list(fit.confidence_interval()) if len(a) > 3 else None,
                )
            else:
                rho, p = stats.spearmanr(a, b)
                out.update(
                    statistic=rho,
                    effect=rho,
                    effect_name="Spearman rho",
                    note="asymptotic p; consider permutation inference for small samples",
                )
    else:
        group = t["group"]
        levels = t["levels"]
        if not isinstance(levels, list) or len(levels) < 2 or len(set(levels)) != len(levels):
            raise ValueError("provide ordered distinct levels with matching types")
        if len(levels) != 2 and method not in ("anova", "kruskal"):
            raise ValueError("two ordered levels required")
        numbers(df, [y])
        sub = df[df[group].isin(levels)].dropna(subset=[y]).copy()
        arrays = [sub.loc[sub[group] == g, y].to_numpy(float) for g in levels]
        if any(len(a) < 2 for a in arrays):
            raise ValueError("each requested group needs >=2 observations")
        out["group_diagnostics"] = [diagnostics(a) for a in arrays]
        if method in ("paired", "wilcoxon"):
            pair = t["pair"]
            if sub[pair].isna().any() or sub.duplicated([pair, group]).any():
                raise ValueError("missing or ambiguous pair ID")
            mat = sub.pivot(index=pair, columns=group, values=y)[levels].dropna()
            if len(mat) < 2:
                raise ValueError("too few complete pairs")
            sub = sub[sub[pair].isin(mat.index)]
            d = (mat.iloc[:, 0] - mat.iloc[:, 1]).to_numpy(float)
            out.update(pairs=len(d), difference_diagnostics=diagnostics(d))
            if not d.any():
                raise ValueError("all paired differences zero")
            if method == "paired":
                fit = stats.ttest_1samp(d, 0)
                out.update(
                    statistic=fit.statistic,
                    df=len(d) - 1,
                    interval=list(fit.confidence_interval()),
                    effect=d.mean(),
                    effect_name="mean paired difference",
                )
                p = fit.pvalue
            else:
                w, p = stats.wilcoxon(d, zero_method="wilcox", alternative="two-sided")
                out.update(
                    statistic=w,
                    effect=float(np.median(d)),
                    effect_name="sample median paired difference",
                )
        elif t.get("pair"):
            raise ValueError("pair only for paired tests")
        elif method in ("welch", "mannwhitney"):
            a, b = arrays
            if method == "welch":
                fit = stats.ttest_ind(a, b, equal_var=False)
                p = fit.pvalue
                out.update(
                    statistic=fit.statistic,
                    interval=list(fit.confidence_interval()),
                    df=fit.df,
                    effect=a.mean() - b.mean(),
                    effect_name="mean difference",
                )
            else:
                u, p = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
                out.update(
                    statistic=u, effect=2 * u / (len(a) * len(b)) - 1, effect_name="rank-biserial r"
                )
        elif method == "anova":
            f, p = stats.f_oneway(*arrays)
            all_y = sub[y].to_numpy(float)
            between = sum(len(a) * (a.mean() - all_y.mean()) ** 2 for a in arrays)
            levene = stats.levene(*arrays, center="median").pvalue
            out.update(
                statistic=f,
                df=[len(arrays) - 1, len(sub) - len(arrays)],
                levene_p=levene,
                effect=between / np.sum((all_y - all_y.mean()) ** 2),
                effect_name="eta squared",
            )
        elif method == "kruskal":
            h, p = stats.kruskal(*arrays)
            out.update(
                statistic=h,
                effect=(h - len(arrays) + 1) / (len(sub) - len(arrays)),
                effect_name="adjusted rank eta squared (can be negative)",
            )
        else:
            raise ValueError(f"unsupported method {method}")
    out.update(n=len(sub), excluded=len(df) - len(sub), p=float(p))
    if out["statistic"] is not None and not math.isfinite(out["statistic"]):
        raise ValueError("undefined statistic")
    if not math.isfinite(out["p"]):
        raise ValueError("undefined p")
    return out, sub["__rid"].tolist()


def adjust(items, mode):
    if mode not in ("holm", "bh", "none"):
        raise ValueError("adjust must be holm, bh or none")
    for family in {x["request"].get("family", "all") for x in items}:
        ordered = sorted(
            [x for x in items if x["request"].get("family", "all") == family],
            key=lambda x: x.get("p", 1),
        )
        m = len(ordered)
        acc = 1.0 if mode == "bh" else 0.0
        for i in reversed(range(m)) if mode == "bh" else range(m):
            item = ordered[i]
            p = item.get("p", 1.0)
            if mode == "bh":
                acc = min(acc, p * m / (i + 1))
            elif mode == "holm":
                acc = min(1.0, max(acc, (m - i) * p))
            else:
                acc = p
            if "p" in item:
                item.update(p_adjusted=acc, adjustment=mode, family_size=m)


def analyze(df, plan, out, run, note):
    from common import encode, write

    rows, members = summaries(df, plan.get("summaries", []), plan)
    run["summaries"] = rows
    if any(row["n"] == 0 for row in rows):
        note("unresolved", "At least one summary has no valid measurements")
    if rows:
        save_csv(
            pd.DataFrame(
                [{**r, "group": encode(r["group"]).strip().replace("\n", " ")} for r in rows]
            ),
            out / "statistics.csv",
        )
    tests = run["tests"] = []
    used = {r["id"] for r in rows}
    run["contrasts"], extra = contrasts(df, plan.get("contrasts", []), used, note)
    members.extend(extra)
    for opt in plan.get("tests", []):
        tid = check_id(opt["id"])
        if tid in used:
            raise ValueError("duplicate statistic id")
        used.add(tid)
        try:
            with warnings.catch_warnings(record=True) as ws:
                warnings.simplefilter("always")
                item, ids = inference(df, opt)
                item["warnings"] = list(dict.fromkeys(str(w.message) for w in ws))
                encode(item)
            for w in item["warnings"]:
                note("warning", f"{tid}: {w}")
            tests.append(item)
            members.extend([tid, rid, 1] for rid in ids)
        except Exception as exc:
            tests.append({"id": tid, "request": opt, "status": "unresolved", "error": str(exc)})
            note("unresolved", f"{tid}: {exc}")
    adjust(tests, plan.get("adjust", "holm"))
    write(out / "tests.json", tests)
    save_csv(pd.DataFrame(members, columns=["id", "rid", "included"]), out / "membership.csv")
