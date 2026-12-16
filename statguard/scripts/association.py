"""Ancillary methods for numeric associations, binary outcomes and adjusted models."""
import numpy as np
import pandas as pd
from scipy import stats as st
from data import Stop
from estimates import bootstrap, shape


def correlation(frame, x, y, method, rng, alpha, reps):
    a, b = (frame[c].to_numpy(float) for c in (x,y))
    if len(a) < 4 or min(np.ptp(a),np.ptp(b)) == 0:
        raise Stop("Correlation needs >=4 complete observations and nonconstant variables", "INSUFFICIENT_DATA")
    if method == "pearson":
        r = st.pearsonr(a,b)
        ci = list(r.confidence_interval(1-alpha))
        label = "Fisher z"
        df = len(a)-2
    elif method in ("spearman","kendall"):
        fn = st.spearmanr if method == "spearman" else st.kendalltau
        r = fn(a,b)
        def rho(u,v):
            return np.array([fn(e,f)[0] if min(np.ptp(e),np.ptp(f)) else np.nan for e,f in zip(u,v)])
        ci = bootstrap([a,b], rho, rng, alpha, reps, True)
        label, df = "paired percentile bootstrap", None
    else:
        raise Stop("Specify pearson/spearman/kendall")
    return dict(method=method, effect=method, estimate=r[0], statistic=r[0], p=r[1],
                df=df, ci=ci, ci_method=label, n=len(a), direction=f"{x} vs {y}")


def binary(frame, a, groups, alpha):
    y,g = a["y"],a["group"]
    event = str(a["event"])
    if frame[y].nunique()!=2 or event not in set(frame[y]) or len(groups)!=2:
        raise Stop("Binary comparison requires two groups and two categories including event")
    if a["kind"] == "mcnemar":
        from statsmodels.stats.contingency_tables import mcnemar
        u = frame.pivot(index=a["id"], columns=g, values=y)[groups].dropna()
        if len(u)<2:
            raise Stop("No usable pairs", "INSUFFICIENT_DATA")
        i,j = [(u[c]==event).astype(int) for c in groups]
        tab = pd.crosstab(i,j).reindex(index=[1,0],columns=[1,0],fill_value=0).to_numpy()
        v,w = tab[0,1],tab[1,0]
        if not v+w:
            raise Stop("No discordant pairs", "NOT_APPLICABLE")
        t = mcnemar(tab, exact=True)
        ci = st.binomtest(v,v+w).proportion_ci(1-alpha)
        return dict(method="exact McNemar", statistic=t.statistic, p=t.pvalue, df=None,
                    effect="discordant fraction in favor of first (null 0.5)", estimate=v/(v+w),
                    ci=[ci.low, ci.high], ci_method="exact binomial", n_pairs=len(u),
                    table=tab.tolist(), direction=groups, event=event)
    from statsmodels.stats.proportion import confint_proportions_2indep
    tab = pd.crosstab(frame[g],frame[y].eq(event)).reindex(index=groups,columns=[True,False],fill_value=0).to_numpy()
    chi, p, df, expected = st.chi2_contingency(tab, correction=False)
    if expected.min()<5:
        _,p = st.fisher_exact(tab)
        stat,df,method = int(tab[0,0]),None,"Fisher exact (observed upper-left count)"
    else:
        stat,method = chi,"Pearson chi-square"
    (u,v),(w,z)=map(lambda row: list(map(int,row)),tab)
    ci = confint_proportions_2indep(u,u+v,w,w+z,method="newcomb",alpha=alpha)
    return dict(method=method, statistic=stat, df=df, p=p, direction=groups, event=event, n=len(frame),
                effect="risk difference", estimate=u/(u+v)-w/(w+z), ci=list(ci), ci_method="Newcombe",
                risk_ratio=(u/(u+v))/(w/(w+z)) if w else None, odds_ratio=u*z/(v*w) if v*w else None,
                cramers_v=np.sqrt(chi/len(frame)), table=tab.tolist(), expected=expected.tolist())


def model(frame,a,alpha):
    import statsmodels.api as sm
    from statsmodels.stats.diagnostic import het_breuschpagan
    x = sm.add_constant(frame[a["predictors"]].astype(float),has_constant="add")
    y = frame[a["y"]]
    if len(frame)<=x.shape[1]+1 or np.linalg.matrix_rank(x)<x.shape[1]:
        raise Stop("Model has no residual df or is rank deficient", "NOT_APPLICABLE")
    if y.nunique()<2:
        raise Stop("Constant response", "NOT_APPLICABLE")
    if a["kind"]=="ols":
        fit=sm.OLS(y.astype(float),x).fit(cov_type="HC3",use_t=True)
        if np.allclose(fit.resid,0):
            raise Stop("Perfect fit; inspect leakage", "NOT_APPLICABLE")
        checks=dict(residual_normality=shape(fit.resid), BP_p=het_breuschpagan(fit.resid,x)[1],
                    r_squared=fit.rsquared, adjusted_r_squared=fit.rsquared_adj,
                    condition_number=fit.condition_number, max_cooks_D=max(fit.get_influence().cooks_distance[0]))
        effect, transform, method = "slope",float,"OLS HC3"
    else:
        if y.nunique()!=2 or str(a["event"]) not in set(y):
            raise Stop("Need two levels and a valid event for logit")
        fit=sm.Logit(y.eq(str(a["event"])).astype(int),x).fit(disp=False)
        if not fit.mle_retvals["converged"] or max(fit.bse)>1e4:
            raise Stop("Nonconvergence or separation", "NOT_APPLICABLE")
        checks=dict(event=a["event"], convergence=True, pseudo_r_squared=fit.prsquared)
        effect, transform, method = "odds ratio",np.exp,"Logit"
    ci=fit.conf_int(alpha)
    result=[dict(method=method, term=c, effect=effect, estimate=transform(fit.params[c]),
                 statistic=fit.tvalues[c], df=fit.df_resid if a["kind"]=="ols" else None,
                 p=fit.pvalues[c], ci=[transform(v) for v in ci.loc[c]], ci_method=method+" Wald",
                 n=len(frame), direction=c+" -> "+a["y"]) for c in a["predictors"]]
    checks["intercept"]=fit.params["const"]
    return result, checks
