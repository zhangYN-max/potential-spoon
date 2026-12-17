import numpy as np
import pandas as pd
from data import Stop
from evidence import risk

def columns(a):
    return list(dict.fromkeys([a["y"]]+[a[k] for k in ("x","group","id","cluster","unit_id") if a.get(k)]+a.get("predictors",[])))

def prepare(d,a,meta,flow,risks):
    cols=columns(a)
    kind,y,g=a['kind'],a['y'],a.get('group')
    if any(c not in d for c in cols):raise Stop('Check absent fields '+str(set(cols)-set(d)))
    if set(cols)&set(flow['blocked_fields']):raise Stop('Review ambiguous inputs '+str(set(cols)&set(flow['blocked_fields'])))
    if not a.get('basis') and kind!='describe':raise Stop('Document independent units, target and design source')
    if kind in ('independent','paired','categorical','mcnemar') and not g:raise Stop('Supply group')
    if g and meta[g]['type'] not in ('category','ordinal'):raise Stop('Grouping requires categorical semantics')
    if g and kind in ('ols','logit','correlation'):raise Stop('Prespecify strata or predictors; implicit grouping not supported')
    if a.get('cluster') and kind!='ols':raise Stop('Requires cluster-aware model; choose an appropriate design')
    if a.get('unit_id') and d[a['unit_id']].dropna().duplicated().any() and kind not in ('paired','mcnemar','describe'):
        if not (kind=='ols' and a.get('cluster')==a['unit_id']):raise Stop('Repeated unit: declare clustering or matched structure')
    for c in [*a.get('predictors',[]),*([a['x']] if a.get('x') else [])]:
        if meta[c]['type']!='numeric':raise Stop('Numeric predictors only; explicitly encode category first')
    if kind in ('categorical','mcnemar','logit') and meta[y]['type'] not in ('category','ordinal'):raise Stop('Categorical outcome required')
    if kind not in ('categorical','mcnemar','logit','describe') and meta[y]['type'] not in ('numeric','ordinal'):raise Stop('Numeric or ordered outcome required')
    if a.get('conditions'):
        if not set(a['conditions'])<=set(d.columns):raise Stop('Unknown condition columns')
        rep=d.duplicated(a['conditions'],keep=False)
        if rep.any():risk(risks,'conditions','check dependency, do not collapse',int(rep.sum()),'Are repeats nested in an independent unit?')
    groups=list(map(str,a.get('order',[]))) or (sorted(d[g].dropna().unique()) if g else ['all'])
    if g and (len(set(groups))!=len(groups) or set(groups)!=set(d[g].dropna().unique())):raise Stop('Order must include each actual level once')
    if g and len(groups)<2 and kind!='describe':raise Stop('Too few groups','INSUFFICIENT_DATA')
    missing=d[cols].isna().any(axis=1)
    if g:
        rates=missing.groupby(d[g]).mean()
        if len(rates) and rates.max()-rates.min()>=.1:risk(risks,'imbalance','report endpoint selection by group',rates.to_dict(),'Investigate differential missingness?')
    f=d.loc[~missing,cols].copy()
    if kind in ('paired','mcnemar'):
        idx=a['id']
        if f.duplicated([idx,g]).any():raise Stop('Unresolved within-unit replicates')
        counts=f.groupby(idx)[g].transform('nunique')
        f=f[counts==len(groups)].sort_values(idx)
    if not len(f) or (g and set(groups)!=set(f[g])):raise Stop('No complete data for one or more groups','INSUFFICIENT_DATA')
    if meta[y]['type']=='ordinal' and kind not in ('categorical','mcnemar','describe'):
        if kind not in ('independent','paired') or a.get('estimand')!='rank' or not meta[y].get('levels'):
            raise Stop('Require ordered levels and rank estimand')
        a['ordinal']=True
        f[y]=f[y].map({v:i for i,v in enumerate(meta[y]['levels'])}).astype(float)
    return f,groups
