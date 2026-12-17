"""Inference kernels. Arrays are ordered: first minus second, paired units aligned."""
import itertools
import numpy as np
from scipy import stats as st
from scipy.special import gammaln
from data import Stop


def bootstrap(xs, fn, rng, alpha, reps, paired=False):
    # Resample independent groups separately and preserve paired rows.
    out = []
    for start in range(0, reps, 64):
        b = min(64, reps-start)
        idx = None
        draws = []
        for x in xs:
            if not paired or idx is None:
                idx = rng.integers(len(x), size=(b, len(x)))
            draws.append(x[idx])
        with np.errstate(divide="ignore", invalid="ignore"):
            out.extend(np.asarray(fn(*draws)).tolist())
    usable = np.asarray(out)[np.isfinite(out)]
    if len(usable) < .95*reps or np.ptp(usable) == 0:
        return None
    return np.quantile(usable, [alpha/2, 1-alpha/2]).tolist()


def shape(x):
    if len(x) < 3 or np.ptp(x) == 0:
        return {"test": "Shapiro-Wilk", "reason": "n<3 or constant"}
    if len(x) > 5000:
        return {"test": "Shapiro-Wilk", "reason": "n>5000; inspect QQ and skew","large_n":True,
                "skew":st.skew(x,bias=False),"excess_kurtosis":st.kurtosis(x,bias=False)}
    w, p = st.shapiro(x)
    return dict(test="Shapiro-Wilk", W=w, p=p,large_n=len(x)>300,
                skew=st.skew(x,bias=False),excess_kurtosis=st.kurtosis(x,bias=False))


def summary(x, total, alpha):
    n = len(x)
    r = dict(total=total, n=n, unavailable=total-n)
    if n:
        lo, q1, med, q3, hi = np.percentile(x, [0, 25, 50, 75, 100])
        r.update(mean=x.mean(), min=lo, q1=q1, median=med, q3=q3, max=hi, iqr=q3-q1)
        if n > 1:
            sd = x.std(ddof=1)
            se = sd/np.sqrt(n)
            r.update(sd=sd, se=se)
            if se > 0:
                h = st.t.ppf(1-alpha/2, n-1)*se
                r.update(mean_ci=[x.mean()-h, x.mean()+h])
        if n > 2 and hi > lo:
            r.update(skew=st.skew(x, bias=False))
    return r


def outliers(x, rule):
    if rule == "none" or len(x) < 4:
        return np.zeros(len(x), dtype=bool), None
    if rule == "mad":
        med = np.median(x)
        width = 3.5*st.median_abs_deviation(x, scale="normal")
        if width == 0:
            return np.zeros(len(x), dtype=bool), None
        lo, hi = med-width, med+width
    elif rule == "iqr":
        a, b = np.quantile(x, [.25, .75])
        lo, hi = a-1.5*(b-a), b+1.5*(b-a)
    else:
        raise Stop("outliers must be iqr/mad/none")
    return (x < lo) | (x > hi), [lo, hi]


def delta(x, y):
    # 2*U/(nx*ny)-1. Pooled average ranks award half credit to ties.
    n = x.shape[-1]
    r = st.rankdata(np.concatenate((x, y), axis=-1), axis=-1)[..., :n].sum(axis=-1)
    return 2*(r-n*(n+1)/2)/(n*y.shape[-1])-1


def eta(*xs):
    n = sum(x.shape[-1] for x in xs)
    mu = sum(x.sum(axis=-1) for x in xs)/n
    between = sum(x.shape[-1]*(x.mean(axis=-1)-mu)**2 for x in xs)
    within = sum(x.var(axis=-1)*x.shape[-1] for x in xs)
    return between/(between+within)


def contrast(xs, method, paired, rng, alpha, reps):
    a, b = xs
    n, m = len(a), len(b)
    if min(n, m) < 2:
        raise Stop("Need >=2 per group/pairs", "INSUFFICIENT_DATA")
    if paired and np.ptp(a-b) == 0:
        raise Stop("Paired differences are constant", "NOT_APPLICABLE")
    if method == "rank":
        if paired:
            diff = a-b
            w, p = st.wilcoxon(diff, zero_method="wilcox", alternative="two-sided")
            def signed(x):
                r = st.rankdata(np.abs(x), axis=-1)*(x != 0)
                # Re-rank absolute nonzero differences within each resample.
                r = np.where(x != 0, r-(x == 0).sum(axis=-1, keepdims=True), 0)
                return (r*np.sign(x)).sum(axis=-1)/r.sum(axis=-1)
            return dict(method="Wilcoxon signed-rank", statistic=w, df=None, p=p,
                        effect="matched rank-biserial", estimate=signed(diff),
                        ci=bootstrap([diff], signed, rng, alpha, reps), ci_method="percentile bootstrap")
        if np.ptp(np.r_[a,b]) == 0:
            raise Stop("All observations tied", "NOT_APPLICABLE")
        u, p = st.mannwhitneyu(a, b, alternative="two-sided", method="auto")
        return dict(method="Mann-Whitney U", statistic=u, df=None, p=p,
                    effect="Cliff delta", estimate=delta(a,b),
                    ci=bootstrap(xs, delta, rng, alpha, reps), ci_method="percentile bootstrap")
    if not paired and min(np.ptp(a),np.ptp(b)) == 0:
        raise Stop("Constant group: inspect measurement precision, t inference withheld", "NOT_APPLICABLE")
    v1, v2 = a.var(ddof=1), b.var(ddof=1)
    sp = np.sqrt(((n-1)*v1+(m-1)*v2)/(n+m-2))
    diff = a.mean()-b.mean()
    if paired:
        se, df, label = (a-b).std(ddof=1)/np.sqrt(n), n-1, "paired t"
        aux = dict(cohen_dz=diff/(a-b).std(ddof=1))
    else:
        if method == "pooled":
            se, df, label = sp*np.sqrt(1/n+1/m), n+m-2, "Student t"
        else:
            se = np.sqrt(v1/n+v2/m)
            df = se**4/((v1/n)**2/(n-1)+(v2/m)**2/(m-1))
            label = "Welch t"
        d = diff/sp
        nu = n+m-2
        J = np.exp(gammaln(nu/2)-.5*np.log(nu/2)-gammaln((nu-1)/2))
        def standardized(u,v):
            scale=np.sqrt(((n-1)*u.var(axis=-1,ddof=1)+(m-1)*v.var(axis=-1,ddof=1))/nu)
            return J*(u.mean(axis=-1)-v.mean(axis=-1))/scale
        aux = dict(cohen_d=d, hedges_g=d*J, standardized_scale="pooled sample SD",
                   hedges_ci=bootstrap(xs,standardized,rng,alpha,reps))
    h = st.t.ppf(1-alpha/2, df)*se
    return dict(method=label, statistic=diff/se, df=df, p=2*st.t.sf(abs(diff/se),df),
                effect="mean difference", estimate=diff, se=se, ci=[diff-h,diff+h], ci_method="t", **aux)


def omnibus(xs, method, paired, rng, alpha, reps):
    k = len(xs)
    ns = np.array(list(map(len, xs)))
    N = ns.sum()
    if min(ns) < 2 or np.ptp(np.concatenate(xs)) == 0:
        raise Stop("No within-design variation or insufficient n", "INSUFFICIENT_DATA")
    if paired:
        if method != "rank":
            raise Stop("Use rank for Friedman or fit a design-specific repeated-measures model", "NOT_APPLICABLE")
        f, p = st.friedmanchisquare(*xs)
        def concordance(*arr):
            z = np.stack(arr, axis=-1)
            ranks = st.rankdata(z, axis=-1)
            numerator = np.square(ranks.mean(axis=-2)-(k+1)/2).sum(axis=-1)
            denominator = np.square(ranks-(k+1)/2).sum(axis=-1).mean(axis=-1)
            return numerator/denominator
        return dict(method="Friedman", statistic=f, df=k-1, p=p, effect="Kendall W",
                    estimate=f/(ns[0]*(k-1)), ci=bootstrap(xs, concordance, rng, alpha, reps, True),
                    ci_method="block bootstrap")
    if method == "rank":
        h, p = st.kruskal(*xs)
        def epsilon(*arr):
            r = st.rankdata(np.concatenate(arr, axis=-1), axis=-1)
            return eta(*np.split(r, np.cumsum(ns)[:-1], axis=-1))
        return dict(method="Kruskal-Wallis", statistic=h, df=k-1, p=p, effect="rank epsilon squared H/(N-1)",
                    estimate=h/(N-1), ci=bootstrap(xs, epsilon, rng, alpha, reps), ci_method="stratified bootstrap")
    means = np.array([x.mean() for x in xs])
    variances = np.array([x.var(ddof=1) for x in xs])
    if min(variances) <= 0:
        raise Stop("Constant group, inspect variance", "NOT_APPLICABLE")
    if method == "pooled":
        f, p = st.f_oneway(*xs)
        df2, label = N-k, "one-way ANOVA"
        def omega(*arr):
            ratio=eta(*arr)
            noise=(1-ratio)/(N-k)
            return (ratio-(k-1)*noise)/(1+noise)
        return dict(method=label,statistic=f,df=[k-1,df2],p=p,effect="omega squared",
                    estimate=omega(*xs),ci=bootstrap(xs,omega,rng,alpha,reps),ci_method="stratified bootstrap")
    else:
        w = ns/variances
        v = ((1-w/w.sum())**2/(ns-1)).sum()/(k*k-1)
        f = (w*(means-np.average(means, weights=w))**2).sum()/((k-1)*(1+2*(k-2)*v))
        df2, label = 1/(3*v), "Welch ANOVA"
        p = st.f.sf(f,k-1,df2)
    return dict(method=label, statistic=f, df=[k-1, df2], p=p, effect="descriptive eta squared",
                estimate=eta(*xs), ci=bootstrap(xs, eta, rng, alpha, reps), ci_method="stratified bootstrap")


def adjust(rows, method, alpha, family):
    if not rows:
        return
    p = np.array([r["p"] for r in rows])
    n = len(p)
    order = np.argsort(p)
    if method == "holm":
        corrected = np.maximum.accumulate(p[order]*np.arange(n, 0, -1))
    elif method == "bh":
        corrected = np.minimum.accumulate((p[order]*n/np.arange(1,n+1))[::-1])[::-1]
    elif method == "bonferroni":
        corrected = p[order]*n
    elif method == "none":
        corrected = p[order]
    else:
        raise Stop("Unknown multiplicity policy")
    for i, adj in zip(order, corrected):
        rows[i].update(family=family, family_size=n, correction=method, p_adjusted=min(1., adj),
                       reject=bool(adj <= alpha))


def pairs(labels):
    return itertools.combinations(range(len(labels)), 2)
