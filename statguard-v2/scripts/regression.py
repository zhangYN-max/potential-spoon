"""Ancillary methods for numeric associations, binary outcomes and adjusted models."""
import numpy as np
import pandas as pd
from scipy import stats as st
from data import Stop
from effects import bootstrap, shape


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
        from statsmodels.stats.outliers_influence import variance_inflation_factor
        from statsmodels.stats.diagnostic import linear_reset
        ols=sm.OLS(y.astype(float),x)
        opts=dict(cov_type="HC3",use_t=True)
        df=len(y)-x.shape[1]
        method="OLS HC3"
        if a.get("cluster"):
            ids=frame[a["cluster"]]
            if ids.nunique()<3:raise Stop("Too few clusters","INSUFFICIENT_DATA")
            opts.update(cov_type="cluster",cov_kwds=dict(groups=ids.to_numpy(),use_correction=True,df_correction=True))
            df=ids.nunique()-1
            method="OLS cluster t"
        fit=ols.fit(**opts)
        if np.allclose(fit.resid,0):
            raise Stop("Perfect fit; inspect leakage", "NOT_APPLICABLE")
        checks=dict(residual_normality=shape(fit.resid), BP_p=het_breuschpagan(fit.resid,x)[1],
                    r_squared=fit.rsquared, adjusted_r_squared=fit.rsquared_adj,
                    condition_number=fit.condition_number, max_cooks_D=max(fit.get_influence().cooks_distance[0]))
        influence=fit.get_influence().cooks_distance[0]
        checks.update(vif={c:variance_inflation_factor(x.to_numpy(),i) for i,c in enumerate(x.columns) if i},
                      cooks_rows=frame.index[influence>4/len(frame)].tolist(),cooks_D=influence,
                      residuals=fit.resid.tolist(),fitted=fit.fittedvalues.tolist(),
                      residual_df=fit.df_resid,clusters=df+1 if a.get("cluster") else None)
        try:
            checks["RESET_p"]=float(linear_reset(ols.fit(),power=2,use_f=True,cov_type='HC3').pvalue)
        except Exception as e:checks["RESET_unavailable"]=str(e)
        effect, transform = "slope",float
    else:
        if y.nunique()!=2 or str(a["event"]) not in set(y):
            raise Stop("Need two levels and a valid event for logit")
        fit=sm.Logit(y.eq(str(a["event"])).astype(int),x).fit(disp=False)
        if not fit.mle_retvals["converged"] or max(fit.bse)>1e4:
            raise Stop("Nonconvergence or separation", "NOT_APPLICABLE")
        checks=dict(event=a["event"], convergence=True, pseudo_r_squared=fit.prsquared)
        effect, transform, method,df = "odds ratio",np.exp,"Logit",None
    ci=fit.conf_int(alpha)
    result=[dict(method=method, term=c, effect=effect, estimate=transform(fit.params[c]),
                 statistic=fit.tvalues[c], df=df,
                 p=fit.pvalues[c], ci=[transform(v) for v in ci.loc[c]], ci_method=method+" Wald",
                 n=len(frame), direction=c+" -> "+a["y"]) for c in a["predictors"]]
    checks["intercept"]=fit.params["const"]
    return result, checks
