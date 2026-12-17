"""Independent identities for comparable statistics, not a second inference engine."""
import math,statistics,csv
from collections import defaultdict

def close(x,y):
    return math.isclose(float(x),float(y),rel_tol=2e-6,abs_tol=1e-10)

def csv_rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def identities(c,out):
    from scipy import stats
    errors=[]
    families=defaultdict(list)
    a=c['alpha']
    f=c['flow']
    clean=csv_rows(out/'clean.csv')
    if len(csv_rows(out/'raw.csv'))!=f['raw'] or len(clean)!=f['kept'] or f['raw']!=f['kept']+f['excluded']:
        errors.append('flow: raw != kept + excluded, reconcile input rows')
    for r in c['analyses']:
        if 'n' not in r:continue
        prefix=r['id']+' '
        rows=csv_rows(out/r['analysis_file'])
        idx=[int(x['__row']) for x in rows]
        if idx!=r['rows'] or len(set(idx))!=r['n'] or set(idx)&set(r['excluded_rows']) or set(idx+r['excluded_rows'])!={int(x['__row']) for x in clean}:
            errors.append(prefix+'sample conservation failed')
        plan=r['plan']
        y,g=plan['y'],plan.get('group')
        groups={}
        for k,d in r.get('descriptive',{}).items():
            vals=groups[k]=[float(x[y]) for x in rows if not g or x[g]==k]
            if len(vals)!=d['n'] or not close(statistics.mean(vals),d['mean']):errors.append(prefix+'review group n/mean '+k)
        for t in r['tests']+([r['unadjusted']] if 'unadjusted' in r else []):
            lab=t.get('claim',prefix+'unadjusted')
            p=t['p']
            adj=t.get('p_adjusted',p)
            ci=t['ci']
            b=t['estimate']
            if not 0<=p<=1 or not 0<=adj<=1:errors.append(lab+' invalid probability')
            if t.get('reject') is not None and t['reject']!=(adj<=a):errors.append(lab+' decide using adjusted p')
            if 'family' in t:families[t['family']].append(t)
            if ci and None not in ci and ci[0]>ci[1]:errors.append(lab+' reversed limits')
            if t['effect']=='mean difference':
                u,v=[groups[k] for k in t['direction']]
                diff=statistics.mean(u)-statistics.mean(v)
                if not close(diff,b):errors.append(lab+' check direction and means')
                if 'hedges_g' in t:
                    n,m=len(u),len(v)
                    df=n+m-2
                    sd=math.sqrt(((n-1)*statistics.variance(u)+(m-1)*statistics.variance(v))/df)
                    j=math.exp(math.lgamma(df/2)-math.lgamma((df-1)/2))/math.sqrt(df/2)
                    if not close(j*diff/sd,t['hedges_g']):errors.append(lab+' check standardized effect')
                if t['method']=='Welch t':
                    se=math.sqrt(statistics.variance(u)/len(u)+statistics.variance(v)/len(v))
                    if not close(diff/se,t['statistic']):errors.append(lab+' recompute Welch statistic')
            if t['method'] in ('Welch t','Student t','paired t','OLS HC3','OLS cluster t'):
                if not close(2*stats.t.sf(abs(t['statistic']),t['df']),p) or b*t['statistic']<0:errors.append(lab+' check t, df, sign and p')
            if t['method']=='Welch ANOVA':
                from statsmodels.stats.oneway import anova_oneway
                import numpy as np
                alt=anova_oneway([np.array(x) for x in groups.values()],use_var='unequal')
                if not close(alt.statistic,t['statistic']) or not close(alt.pvalue,p):errors.append(lab+' verify Welch ANOVA')
            if ci and None not in ci and t['method'] in ('Welch t','Student t','paired t','OLS HC3','OLS cluster t','Logit','pearson','Games-Howell','Tukey-Kramer'):
                # Fisher z and exact correlation tests are not identical inversions.
                null=1 if t['method']=='Logit' else 0
                target=t.get('simultaneous_p',p)
                if t['method']!='pearson' and abs(target-a)>1e-7 and ((target<a)==(ci[0]<=null<=ci[1])):
                    errors.append(lab+' CI and matching p disagree')
    for name,batch in families.items():
        ordered=sorted(batch,key=lambda t:t['p'])
        if any(t['family_size']!=len(batch) for t in batch):errors.append(name+' check family size')
        method=batch[0]['correction']
        if method in ('holm','bh','bonferroni','none'):
            if any(u['p_adjusted']>v['p_adjusted']+1e-10 for u,v in zip(ordered,ordered[1:])):errors.append(name+' nonmonotone adjustment')
            from statsmodels.stats.multitest import multipletests
            ps=[t['p'] for t in batch]
            expected=ps if method=='none' else multipletests(ps,method='fdr_bh' if method=='bh' else method)[1]
            if any(not close(p,t['p_adjusted']) for p,t in zip(expected,batch)):errors.append(name+' recalculate adjusted p')
    return errors
