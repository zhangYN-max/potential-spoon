"""Independent audit from exported records and the original analysis plan.

No imports from the analysis engine. Distribution tails share SciPy. For Wilcoxon
and Mann-Whitney, rank statistics are independent and p-values are library replays.
"""
import csv
import math
import statistics as st
import warnings
from collections import Counter, defaultdict
from pathlib import Path

from scipy import special, stats


def _csv(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle, strict=True))


def _same(a, b):
    if isinstance(b, (list, tuple)):
        return isinstance(a, (list, tuple)) and len(a) == len(b) and all(
            _same(x, y) for x, y in zip(a, b)
        )
    if isinstance(b, dict):
        return isinstance(a, dict) and all(k in a and _same(a[k], v) for k, v in b.items())
    if b is None or isinstance(b, str):
        return a == b
    if isinstance(a, (str, bool)) or a is None:
        return False
    return math.isfinite(a) and math.isclose(a, b, abs_tol=1e-12, rel_tol=1e-8)


def _interval(theta, se, df):
    half = -float(special.stdtrit(df, 0.025)) * se
    return [theta - half, theta + half]


def _student(theta, se, df, label):
    if not se > 0 or not df > 0:
        raise ValueError("t statistic not estimable")
    t = theta / se
    return dict(effect=theta, effect_name=label, statistic=t, interval=_interval(theta, se, df),
                df=df, p=2 * special.stdtr(df, -abs(t)))


def _diagnostics(x):
    return dict(n=len(x), mean=st.mean(x), sd=st.stdev(x))


def _oneway(groups, welch):
    k = len(groups)
    n = sum(map(len, groups))
    means = [st.mean(g) for g in groups]
    center = st.mean(x for g in groups for x in g)
    ss_between = math.fsum(len(g) * (m - center)**2 for g, m in zip(groups, means))
    ss_error = math.fsum((len(g) - 1) * st.variance(g) for g in groups)
    if welch:
        w = [len(g) / st.variance(g) for g in groups]
        total = math.fsum(w)
        weighted = math.fsum(a * b for a, b in zip(w, means)) / total
        df2 = (k*k - 1) / (3 * math.fsum((1 - a / total)**2 / (len(g) - 1)
                                        for a, g in zip(w, groups)))
        numerator = math.fsum(a * (b - weighted)**2 for a, b in zip(w, means)) / (k-1)
        f = numerator / (1 + 2 * (k-2) / (3 * df2))
    else:
        df2 = n - k
        f = (ss_between / (k - 1)) / (ss_error / df2)
    return dict(statistic=f, p=stats.f.sf(f, k-1, df2), df=[k-1, df2],
                effect=ss_between / (ss_between + ss_error),
                effect_name="classical eta squared (descriptive)" if welch else "eta squared")


def _ranks(values):
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [None] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        for idx in order[i:j]:
            ranks[idx] = (i + j + 1) / 2
        i = j
    return ranks


def _paired(spec, rows):
    pair, group, y = spec["pair"], spec["group"], spec["y"]
    levels = spec["levels"]
    slots = defaultdict(dict)
    for row in rows:
        key, level = row[pair], row[group]
        if key is None or level in slots[key]:
            raise ValueError("ambiguous pair key")
        slots[key][level] = row
    complete = [s for s in slots.values() if all(g in s and s[g][y] is not None for g in levels)]
    used = [s[g] for s in complete for g in levels]
    if "unit_id" in spec:
        u = spec["unit_id"]
        if (len({r[u] for r in used}) != len(complete)
                or any(len({r[u] for r in s.values()}) != 1 for s in complete)):
            raise ValueError("pair-to-unit mismatch")
    a, b = ([s[g][y] for s in complete] for g in levels)
    diff = [x - y for x, y in zip(a, b)]
    n = len(diff)
    if spec["method"] == "paired":
        est = _student(st.mean(diff), st.stdev(diff)/math.sqrt(n), n-1, "mean paired difference")
    else:
        nz = [v for v in diff if v != 0]
        ranks = _ranks(list(map(abs, nz)))
        up = sum(r for v, r in zip(nz, ranks) if v > 0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # SciPy's automatic exact/asymptotic switch is version dependent.
            p = stats.wilcoxon(diff, alternative="two-sided", zero_method="wilcox").pvalue
        est = dict(statistic=min(up, sum(ranks)-up), p=p, effect=st.median(diff),
                   effect_name="sample median paired difference")
    est.update(pairs=n, incomplete_pairs=len(slots)-n, difference_diagnostics=_diagnostics(diff),
               group_diagnostics=[_diagnostics(a), _diagnostics(b)])
    return est, used


def _grouped(spec, rows):
    y, group, levels, method = spec["y"], spec["group"], spec["levels"], spec["method"]
    selected = [r for r in rows if r[group] in levels]
    if method in ("paired", "wilcoxon"):
        return _paired(spec, selected)
    used = [r for r in selected if r[y] is not None]
    samples = [[r[y] for r in used if r[group] == g] for g in levels]
    if method == "welch":
        a, b = samples
        u, v = st.variance(a) / len(a), st.variance(b) / len(b)
        df = (u+v)**2 / (u*u/(len(a)-1) + v*v/(len(b)-1))
        est = _student(st.mean(a)-st.mean(b), math.sqrt(u+v), df, "mean difference")
    elif method in ("anova", "welch_anova"):
        est = _oneway(samples, method == "welch_anova")
    elif method in ("kruskal", "mannwhitney"):
        pooled = [x for g in samples for x in g]
        ranks = _ranks(pooled)
        n, k = len(pooled), len(levels)
        if method == "kruskal":
            offset, variance = 0, 0
            for g in samples:
                avg = st.mean(ranks[offset:offset+len(g)])
                variance += len(g) * (avg - (n+1)/2)**2
                offset += len(g)
            h = variance / st.variance(ranks)
            est = dict(statistic=h, p=special.chdtrc(k-1, h), effect=(h-k+1)/(n-k),
                       effect_name="adjusted rank eta squared (can be negative)")
        else:
            a, b = samples
            u = sum(ranks[:len(a)]) - len(a)*(len(a)+1)/2
            p = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto").pvalue
            est = dict(statistic=u, p=p, effect=2*u/(len(a)*len(b))-1,
                       effect_name="rank-biserial r")
    else:
        raise ValueError("unsupported grouped test")
    est["group_diagnostics"] = list(map(_diagnostics, samples))
    return est, used


def _continuous(method, x, y, rows):
    n, df = len(x), len(x)-2
    if method == "spearman":
        x, y = _ranks(x), _ranks(y)
    mx, my = st.mean(x), st.mean(y)
    dx, dy = [v-mx for v in x], [v-my for v in y]
    xx = math.fsum(v*v for v in dx)
    yy = math.fsum(v*v for v in dy)
    xy = math.fsum(a*b for a, b in zip(dx, dy))
    if method == "linear":
        beta = xy / xx
        e = [b-beta*a for a, b in zip(dx, dy)]
        mse = math.fsum(v*v for v in e) / df
        stderr = math.sqrt(mse / xx)
        est = _student(beta, stderr, df, "OLS slope (y per x)")
        h = [1/n + v*v/xx for v in dx]
        cooks = [None if 1-z <= 1e-12 else v*v*z/(2*mse*(1-z)**2) for v, z in zip(e, h)]
        diag = dict(max_leverage=max(h), residual_sd=math.sqrt(mse), cooks_screen=4/n,
                    max_cooks_d=max((v for v in cooks if v is not None), default=None),
                    undefined_rows=[r["__rid"] for r, c in zip(rows, cooks) if c is None],
                    review_rows=[r["__rid"] for r, c in zip(rows, cooks) if c is not None and c > 4/n])
        est.update(intercept=my-beta*mx, stderr=stderr, r2=1-df*mse/yy, diagnostics=diag)
        return est
    r = max(-1., min(1., xy / math.sqrt(xx) / math.sqrt(yy)))
    if abs(r) > 1 - 1e-14 and all(
        abs(b - xy / xx * a) <= math.sqrt(yy) * 1e-14 for a, b in zip(dx, dy)
    ):
        r = math.copysign(1., r)
    tail = 1 - abs(r)
    p = 0. if tail == 0 else 2 * special.stdtr(df, -abs(r)*math.sqrt(df/(tail*(1+abs(r)))))
    est = dict(statistic=r, effect=r, p=p,
               effect_name="Pearson r" if method == "pearson" else "Spearman rho")
    if method == "pearson" and n > 3:
        if abs(r) == 1:
            est["interval"] = [r, r]
        else:
            delta = special.ndtri(.975)/math.sqrt(n-3)
            est["interval"] = [math.tanh(math.atanh(r)+k*delta) for k in (-1, 1)]
    return est


def _table(method, x, y):
    xs, ys = sorted(set(x)), sorted(set(y))
    cx, cy = Counter(x), Counter(y)
    counts = Counter(zip(x, y))
    obs = [[counts[i, j] for j in ys] for i in xs]
    exp = [[cx[i]*cy[j]/len(x) for j in ys] for i in xs]
    est = dict(row_labels=xs, column_labels=ys, observed=obs, expected=exp,
               min_expected=min(map(min, exp)))
    if method == "chi2":
        chi = sum((o-e)**2/e for a,b in zip(obs,exp) for o,e in zip(a,b))
        df = (len(xs)-1)*(len(ys)-1)
        v = math.sqrt(chi/(len(x)*(min(len(xs), len(ys))-1)))
        est.update(statistic=chi, df=df, p=special.chdtrc(df, chi),
                   effect=v, effect_name="Cramer's V")
    else:
        (a,b), (c,d) = obs
        odds = a*d/(b*c) if b*c else None
        dist = stats.hypergeom(len(x), a+b, a+c)
        probs = dist.logpmf(range(max(0, a-d), min(a+b, a+c)+1))
        cutoff = dist.logpmf(a) + 1e-10
        p = min(1., math.fsum(math.exp(v) for v in probs if v <= cutoff))
        est.update(statistic=odds, effect=odds, effect_name="odds ratio", p=p)
    return est


def _target(spec, rows):
    m = spec["method"]
    if not spec.get("independent") or not spec.get("reason"):
        raise ValueError("missing design justification")
    if m in ("linear", "pearson", "spearman", "chi2", "fisher"):
        a, b = spec["x"], spec["y"]
        used = [r for r in rows if r[a] is not None and r[b] is not None]
        x, y = [r[a] for r in used], [r[b] for r in used]
        est = _table(m, x, y) if m in ("chi2", "fisher") else _continuous(m, x, y, used)
    else:
        est, used = _grouped(spec, rows)
    if "unit_id" in spec:
        ids = [r[spec["unit_id"]] for r in used]
        if None in ids or ("pair" not in spec and len(ids) != len(set(ids))):
            raise ValueError("independent units invalid")
    est.setdefault("interval", None)
    est.update(method=m, n_total=len(rows), n=len(used), excluded=len(rows)-len(used))
    return est, Counter((r["__rid"], "1") for r in used)


def _adjusted(items, mode):
    # Closed form order-statistic envelopes, retaining planned but unavailable tests.
    ps = sorted(items, key=lambda item: item[1])
    n = len(ps)
    for i, (key, p) in enumerate(ps):
        if mode == "holm":
            p = min(1., max((n-j)*ps[j][1] for j in range(i+1)))
        elif mode == "bh":
            p = min(1., min(n*ps[j][1]/(j+1) for j in range(i, n)))
        elif mode != "none":
            raise ValueError("unknown multiplicity rule")
        yield key, p


def check_inference(out, run, plan):
    """Return failures for the exact tests requested, including family and cohort identity."""
    out = Path(out)
    issues = []
    requests = plan.get("tests", [])
    tests = run.get("tests", [])
    if [s["id"] for s in requests] != [s["id"] for s in tests]:
        return ["inference: plan and output IDs/order differ"]
    if not requests:
        return []
    rows = _csv(out / "cleaned.csv")
    numeric = {c for c, opt in plan.get("columns", {}).items() if opt.get("type") in ("integer", "number")}
    for r in rows:
        for c, value in r.items():
            r[c] = None if value == "" else float(value) if c in numeric else value
    groups, membership = defaultdict(list), defaultdict(Counter)
    for m in _csv(out / "membership.csv"):
        membership[m["id"]][m["rid"], m["included"]] += 1
    mode = plan.get("adjust", "holm")
    expected = {}
    for spec, test in zip(requests, tests):
        name = spec["id"]
        family = spec.get("family", "all")
        if test.get("request") != spec:
            issues.append(f"{name}.request differs from plan")
        if "error" in test:
            if (test.get("status") != "unresolved" or membership[name]
                    or "p" in test or "effect" in test or run.get("status") == "ok"):
                issues.append(f"{name}.invalid unresolved result")
            groups[family].append((name, 1.))
            continue
        try:
            target, ids = _target(spec, rows)
            if membership[name] != ids:
                issues.append(f"{name}.membership differs from independent selection")
            groups[family].append((name, target["p"]))
            expected[name] = target
        except Exception as exc:
            issues.append(f"{name}.recompute {type(exc).__name__}: {exc}")
    for group in groups.values():
        for name, p in _adjusted(group, mode):
            if name in expected:
                expected[name].update(p_adjusted=p, family_size=len(group), adjustment=mode)
    for test in tests:
        name = test["id"]
        for key, target in expected.get(name, {}).items():
            if key not in test or not _same(test[key], target):
                issues.append(f"{name}.{key} disagrees with recomputation")
    return issues
