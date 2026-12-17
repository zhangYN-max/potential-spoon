"""Descriptive statistics and explicit opt-in inference."""
from itertools import combinations
import numpy as np


def summarize(values, error="none"):
    a = np.asarray(values, float)
    n = len(a)
    lo, q1, med, q3, hi = np.percentile(a, [0, 25, 50, 75, 100])
    mean = a.mean()
    sd = a.std(ddof=1) if n > 1 else None
    sem = sd / np.sqrt(n) if n > 1 else None
    if error not in ("none", "sd", "sem", "ci95"):
        raise ValueError("error must be none, sd, sem or ci95")
    half = None
    if n > 1 and error != "none":
        if error == "ci95":
            from scipy.stats import t
            half = t.ppf(.975, n-1)*sem
        else:
            half = sd if error == "sd" else sem
    return dict(n=n, mean=mean, sd=sd, sem=sem, median=med, min=lo, max=hi,
                q1=q1, q3=q3, error=error, lower=mean-half if half is not None else None,
                upper=mean+half if half is not None else None)


def contrasts(groups, f):
    method = f.get("test")
    if not method:
        return []
    from scipy import stats
    if not f.get("assumptions"):
        raise ValueError("Confirm sampling unit, independence and method assumptions in assumptions")
    if method not in ("welch", "paired", "mannwhitney"):
        raise ValueError("Unsupported test; use explicit case-specific analysis")
    if bool(f.get("pair")) != (method == "paired"):
        raise ValueError("Paired records require paired test with an explicit pair column")
    out = []
    for left, right in f.get("comparisons", list(combinations(groups, 2))):
        a, b = groups[left], groups[right]
        item = {"left": left, "right": right, "method": method, "alternative": "two-sided",
                "assumptions": f["assumptions"], "p": None, "holm_p": None}
        out.append(item)
        if left == right:
            raise ValueError("Self-comparison")
        if method == "paired":
            key = f["pair"]
            if a[key].duplicated().any() or b[key].duplicated().any() or set(a[key]) != set(b[key]):
                item["reason"] = "unmatched or nonunique pair IDs"
                continue
            a, b = a.sort_values(key), b.sort_values(key)
        x, y = (g[f["y"]].to_numpy(float) for g in (a, b))
        item.update(n_left=len(x), n_right=len(y), mean_difference=x.mean()-y.mean())
        if min(len(x), len(y)) < 2:
            item["reason"] = "insufficient n"
            continue
        if method == "paired":
            res = stats.ttest_rel(x, y) if np.std(x-y) > 0 else None
        elif method == "welch":
            res = stats.ttest_ind(x, y, equal_var=False) if np.std(x)+np.std(y) > 0 else None
        else:
            res = stats.mannwhitneyu(x, y, alternative="two-sided", method="auto")
        if res is not None and np.isfinite([res.statistic, res.pvalue]).all():
            item.update(statistic=res.statistic, p=float(res.pvalue))
        else:
            item["reason"] = "undefined statistic or degenerate variance"
    bound = 0.
    for i, item in enumerate(sorted((r for r in out if r["p"] is not None), key=lambda r: r["p"])):
        bound = max(bound, min(1., (len(out)-i)*item["p"]))
        item["holm_p"] = bound
    return out
