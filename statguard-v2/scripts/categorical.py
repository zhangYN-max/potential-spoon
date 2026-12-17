"""Independent and matched categorical tables; first group and event come first."""
import numpy as np
import pandas as pd
from scipy import stats as st
from data import Stop

def odds(p):
    return p/(1-p) if p<1 else None

def table_test(f,a,groups,rng,alpha,reps):
    y,g=a['y'],a['group']
    levels=sorted(f[y].unique())
    if len(levels)<2:raise Stop('Outcome constant','NOT_APPLICABLE')
    if len(levels)==2:
        event=str(a.get('event',''))
        if event not in levels:raise Stop('Supply event label')
        levels=[event,next(v for v in levels if v!=event)]
    if a['kind']=='mcnemar':
        if len(groups)!=2 or len(levels)!=2:raise Stop('Paired binary required')
        u=f.pivot(index=a['id'],columns=g,values=y)
        tab=pd.crosstab(u[groups[0]],u[groups[1]]).reindex(index=levels,columns=levels,fill_value=0).to_numpy()
        b,c=int(tab[0,1]),int(tab[1,0])
        if not b+c:raise Stop('No discordant pairs','NOT_APPLICABLE')
        bt=st.binomtest(b,b+c)
        ci=bt.proportion_ci(1-alpha)
        return dict(table=tab,levels=levels,method='McNemar exact',p=bt.pvalue,statistic=min(b,c),df=None,
                    effect='matched odds ratio',estimate=b/c if c else None,ci=[odds(ci.low),odds(ci.high)],
                    ci_method='conditional exact; null upper means unbounded',n_pairs=len(u))
    tab=pd.crosstab(f[g],f[y]).reindex(index=groups,columns=levels,fill_value=0).to_numpy()
    chi,p,df,e=st.chi2_contingency(tab,correction=False)
    n=len(f)
    v=np.sqrt(chi/(n*(min(tab.shape)-1)))
    sample=rng.multinomial(n,tab.flatten()/n,size=reps).reshape(reps,*tab.shape)
    exp=sample.sum(2)[:,:,None]*sample.sum(1)[:,None,:]/n
    good=(exp>0).all(axis=(1,2))
    vs=np.sqrt((((sample[good]-exp[good])**2/exp[good]).sum((1,2)))/(n*(min(tab.shape)-1)))
    vci=np.quantile(vs,[alpha/2,1-alpha/2]) if len(vs)>=.95*reps else None
    r=dict(table=tab,expected=e,levels=levels,method='Pearson chi-square',p=p,df=df,statistic=chi,
           effect='Cramer V',estimate=v,ci=vci,ci_method='multinomial percentile bootstrap',cramers_v=v,cramers_ci=vci)
    if tab.shape==(2,2):
        o=st.contingency.odds_ratio(tab,kind='conditional')
        limits=o.confidence_interval(confidence_level=1-alpha)
        r.update(effect='conditional odds ratio',estimate=o.statistic,ci=list(limits),
                 ci_method='conditional exact; null upper means unbounded')
        if e.min()<5:
            r.update(method='Fisher exact',statistic=int(tab[0,0]),df=None,p=st.fisher_exact(tab)[1])
    elif e.min()<5:
        sim=st.random_table.rvs(tab.sum(1),tab.sum(0),size=reps,random_state=rng)
        ge=(((sim-e)**2/e).sum((1,2))>=chi-1e-12).sum()
        r.update(method='fixed margins Monte Carlo chi-square',p=(ge+1)/(reps+1),df=None,draws=reps)
    return r
