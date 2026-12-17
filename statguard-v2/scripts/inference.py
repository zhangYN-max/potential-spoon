import numpy as np
from scipy import stats as st
from effects import shape,summary,outliers,bootstrap,contrast,omnibus,pairs
from regression import model,correlation
from categorical import table_test
from data import Stop
from evidence import risk

def select(xs,a,paired):
    diag={}
    method=a.get('method','auto')
    target=a.get('estimand','mean')
    if target not in ('rank','mean','mean_difference'):raise Stop('Specify mean or rank target')
    diag['normality']=[shape(x) for x in ([xs[0]-xs[1]] if paired and len(xs)==2 else xs)]
    diag['large_sample_note']='Inspect shape and magnitude; a small Shapiro p alone does not change the target'
    diag['sensitive_shape']=any(abs(s.get('skew',0))>1 or abs(s.get('excess_kurtosis',0))>3 for s in diag['normality'])
    if not paired and any(np.ptp(abs(x-np.median(x))) for x in xs):
        lv=st.levene(*xs,center='median')
        diag['levene']={'statistic':lv.statistic,'p':lv.pvalue}
    if method=='auto':
        method='rank' if target=='rank' else 'paired_t' if paired else 'welch'
        if not paired and target!='rank' and len(xs)>2 and a.get('equal_variance_basis') and not diag['sensitive_shape'] and diag.get('levene',{}).get('p',0)>=.05:
            method='pooled'
    if method not in (('rank','paired_t') if paired else ('rank','welch','pooled')) or (method=='rank')!=(target=='rank'):
        raise Stop('Review pairing, method and declared estimand')
    if method=='pooled' and (not a.get('equal_variance_basis') or diag.get('levene',{}).get('p',1)<.05):
        raise Stop('Pooled assumption unsupported; consider Welch')
    diag.update(selected=method,target=target,design=a['basis'],min_n=min(map(len,xs)))
    diag['shape_review']=bool(diag['sensitive_shape'] and diag['min_n']<30 and method!='rank')
    return method,diag

def hl(t,x,y,paired,rng,alpha,reps):
    if max(len(x),len(y))**2*reps>65_000_000:
        t['hl_unavailable']='pairwise median too large; use a bounded-memory estimator'
        return
    def location(u,v):
        if not paired:return np.median(u[..., :,None]-v[...,None,:],axis=(-1,-2))
        i,j=np.triu_indices(len(x))
        return np.median(((u-v)[...,i]+(u-v)[...,j])/2,axis=-1)
    t.update(hl=location(x,y),hl_ci=bootstrap([x,y],location,rng,alpha,reps,paired),hl_method='Hodges-Lehmann shift, percentile bootstrap')

def compare(xs,groups,a,paired,method,rng,alpha,reps):
    k=len(xs)
    tests=[]
    if k>2:
        tests.append(dict(omnibus(xs,method,paired,rng,alpha,reps),role='omnibus',direction=groups))
    if k==2 or a.get('pairwise'):
        if k>16:raise Stop('Too many all-pairs contrasts; specify a smaller scientific question')
        for i,j in pairs(groups):
            x,y=xs[i],xs[j]
            t=contrast([x,y],method,paired,rng,alpha,reps)
            if method=='rank':
                if not a.get('ordinal'):hl(t,x,y,paired,rng,alpha,reps)
                if k>2 and not paired:
                    z=np.concatenate(xs)
                    ranks=np.split(st.rankdata(z),np.cumsum(list(map(len,xs)))[:-1])
                    se=np.sqrt(st.rankdata(z).var(ddof=1)*(1/len(x)+1/len(y)))
                    Z=(ranks[i].mean()-ranks[j].mean())/se
                    t.update(method='Dunn',statistic=Z,p=2*st.norm.sf(abs(Z)),df=None)
            elif k>2 and not paired:
                if method=='pooled':
                    df=sum(map(len,xs))-k
                    mse=sum(v.var(ddof=1)*(len(v)-1) for v in xs)/df
                    se=np.sqrt(mse*(1/len(x)+1/len(y)))
                    label='Tukey-Kramer'
                else:df,se,label=t['df'],t['se'],'Games-Howell'
                z=t['estimate']/se
                q=abs(z)*np.sqrt(2)
                h=st.studentized_range.ppf(1-alpha,k,df)*se/np.sqrt(2)
                t.update(method=label,statistic=q,df=df,se=se,p=2*st.t.sf(abs(z),df),
                         simultaneous_p=float(st.studentized_range.sf(q,k,df)),ci=[t['estimate']-h,t['estimate']+h],
                         ci_method=label+' simultaneous',raw_test='two-sided t before range adjustment')
            tests.append(dict(t,direction=[groups[i],groups[j]],role='contrast',n=[len(x),len(y)]))
    return tests

def compute(f,groups,a,alpha,reps,rng,primary_method=None):
    y,g,kind=a['y'],a.get('group'),a['kind']
    sets=[f[f[g]==v] if g else f for v in groups]
    r=dict(n=len(f),groups=groups,rows=list(f.index),tests=[],assumptions={'basis':a.get('basis')},flagged=[])
    if kind in ('categorical','mcnemar','logit') or (kind=='describe' and f[y].dtype==object):
        r['frequencies']={v:d[y].value_counts().to_dict() for v,d in zip(groups,sets)}
    else:
        xs=[v[y].to_numpy(float) for v in sets]
        r['descriptive']={}
        for v,d,x in zip(groups,sets,xs):
            flags,b=outliers(x,a.get('outliers','iqr'))
            s=summary(x,len(x),alpha)
            if a.get('cluster') or kind=='paired' or a.get('ordinal'):s.pop('mean_ci',None)
            s.update(bounds=b,flagged=d.index[flags].tolist())
            r['flagged']+=s['flagged']
            r['descriptive'][v]=s
    if kind=='describe':return r
    if kind in ('independent','paired'):
        paired=kind=='paired'
        if min(map(len,xs))<2:raise Stop('Need two observations per group','INSUFFICIENT_DATA')
        if primary_method:a=dict(a,method=primary_method)
        method,diag=select(xs,a,paired)
        r['assumptions']=diag
        r['tests']=compare(xs,groups,a,paired,method,rng,alpha,reps)
        if paired:r['pairs']=len(xs[0])
    elif kind in ('categorical','mcnemar'):
        r['tests']=[dict(table_test(f,a,groups,rng,alpha,reps),direction=groups)]
    elif kind=='correlation':
        r['tests']=[correlation(f,a['x'],y,a['method'],rng,alpha,reps)]
        r['assumptions']['marginal_shape']=[shape(f[c].to_numpy(float)) for c in [a['x'],y]]
    elif kind in ('ols','logit'):
        r['tests'],checks=model(f,a,alpha)
        r['assumptions'].update(checks)
        if kind=='ols' and len(a['predictors'])>1:
            r['unadjusted']=model(f,dict(a,predictors=a['predictors'][:1]),alpha)[0][0]
    else:raise Stop('Unsupported analysis '+kind,'NOT_APPLICABLE')
    return r
