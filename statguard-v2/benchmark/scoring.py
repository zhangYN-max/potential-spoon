"""Independent reference for local tasks only. Run on a directory containing A/B/C/input and output."""
import json,sys,sqlite3
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests
import statsmodels.api as sm

def reference(root,k):
    f=pd.read_csv(root/'input/records.csv',dtype=str,keep_default_na=False)
    expected={}
    if k=='A':
        f=f.drop_duplicates('uid').replace('-999',np.nan).dropna()
        for term,cols in [('raw',['x']),('adjusted',['x','z'])]:
            fit=sm.OLS(f.y.astype(float),sm.add_constant(f[cols].astype(float))).fit()
            r=fit.get_robustcov_results(cov_type='cluster',groups=f.batch.to_numpy(),use_t=True)
            expected[term]=[r.params[1],*r.conf_int()[1],r.pvalues[1],r.pvalues[1]]
    if k=='B':
        for q in ('L-M','L-H','M-H'):
            a,b=[f.y[f.arm==g].astype(float) for g in q.split('-')]
            t=stats.ttest_ind(a,b,equal_var=False)
            d=a.mean()-b.mean()
            h=stats.studentized_range.ppf(.95,3,t.df)*np.sqrt((a.var()/len(a)+b.var()/len(b))/2)
            expected[q]=[d,d-h,d+h,t.pvalue,stats.studentized_range.sf(np.sqrt(2)*abs(t.statistic),3,t.df)]
    if k=='C':
        f=f.replace(['NA','9999'],np.nan)
        f.a=f.a.map(lambda s:float(s.split()[0])*(10 if s.endswith('cm') else 1))
        for names,adjust in [('ab','holm'),('cde','fdr_bh')]:
            for c in names:
                a,b=[f[c][f.code==v].dropna().astype(float) for v in ['1','0']]
                t=stats.ttest_ind(a,b,equal_var=False)
                expected[c]=[a.mean()-b.mean(),*t.confidence_interval(),t.pvalue]
            for c,p in zip(names,multipletests([expected[c][3] for c in names],method=adjust)[1]):
                expected[c].append(p)
    return len(f),expected

def score(base,k):
    root=Path(base)/k
    n,ref=reference(root,k)
    p=root/'output'
    data=json.loads((p/'result.json').read_text(encoding='utf-8-sig')) if (p/'result.json').exists() else {}
    rows={x['term']:x for x in data.get('effects',[]) if isinstance(x,dict) and 'term' in x}
    count=0
    for term,exp in ref.items():
        for key,v in zip(['estimate','low','high','p','adjusted'],exp):
            val=rows.get(term,{}).get(key)
            count+=int(type(val) in (int,float) and np.isclose(val,v,rtol=2e-5,atol=1e-8))
    return dict(case=k,case_id=data.get("case_id")==k,n_ok=data.get("n")==n,terms_ok=set(rows)==set(ref),
                correct=count,total=5*len(ref),report=(p/'report.md').is_file(),
                png=any(x.read_bytes().startswith(b'\x89PNG') for x in p.rglob('*.png')))
if __name__=='__main__':
    for k in "ABC":
        print(json.dumps(score(sys.argv[1],k)))
