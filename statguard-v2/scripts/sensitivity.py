"""Replace one endpoint at a time while preserving its test families."""
import numpy as np
from effects import adjust
from evidence import risk
from design import prepare
from inference import compute

def alternatives(d,f,groups,a,r,plan,flow,seed,risks):
    variants={}
    if flow['unkeyed_repeats']:variants['deduplicate']=flow['unkeyed_repeats']
    if r['flagged']:
        variants['without_flags']=r['flagged']
        risk(risks,'outlier','retain in primary; recompute separately',r['flagged'])
    if r['assumptions'].get('cooks_rows'):variants['influence']=r['assumptions']['cooks_rows']
    result={}
    for key,ids in variants.items():
        try:
            reduced=d.drop(index=ids,errors='ignore')
            alt,names=prepare(reduced,a,plan['fields'],flow,[])
            if names!=groups:raise ValueError('group lost')
            run=compute(alt,names,a,plan['alpha'],plan['reps'],np.random.default_rng(seed),r['assumptions'].get('selected'))
            result[key]=dict(excluded_ids=sorted(set(f.index)-set(alt.index)),n=run['n'],tests=run['tests'],
                             descriptive=run.get('descriptive'),frequencies=run.get('frequencies'))
        except Exception as e:
            result[key]=dict(unavailable=str(e))
            risk(risks,'sensitivity','incomplete',str(e))
    return result

def correct(rows,alpha):
    families={}
    failed=set()
    for r in rows:
        a=r['plan']
        fam=a.get('family','primary')
        if r['status'] not in ('SUCCESS','PARTIAL'):failed.add(fam)
        for j,t in enumerate(r['tests'],1):
            t['claim']=r['id']+f'.T{j}'
            if 'simultaneous_p' in t:
                t.update(p_adjusted=t['simultaneous_p'],correction=t['method'],family=r['id']+'.pairs',
                         family_size=len(r['tests'])-1,reject=t['simultaneous_p']<=alpha)
            else:
                name=r['id']+'.pairs' if len(r['groups'])>2 and t.get('role')=='contrast' else fam
                method='holm' if name!=fam else a.get('adjust','bh' if fam=='exploratory' else 'holm')
                t['family']=name
                families.setdefault(name,[]).append((method,t))
    for fam,pool in families.items():
        methods={v[0] for v in pool}
        if len(methods)>1:raise ValueError('Mixed correction for '+fam)
        batch=[t for _,t in pool]
        adjust(batch,pool[0][0],alpha,fam)
        if fam in failed:
            for t in batch:t.update(reject=None,incomplete_family=True)
    for r in rows:
        for alt in r.get('sensitivity',{}).values():
            if 'tests' not in alt:continue
            replacements={}
            for main,t in zip(r['tests'],alt['tests'],strict=True):
                key=main['family']
                t.update(claim=main['claim'],family=key)
                if 'simultaneous_p' in t:
                    t.update(p_adjusted=t['simultaneous_p'],correction=t['method'],
                             family_size=main['family_size'],reject=t['simultaneous_p']<=alpha)
                else:replacements.setdefault(key,{})[main['claim']]=t
            for key,rep in replacements.items():
                pool=families[key]
                adjust([rep.get(t['claim'],dict(t)) for _,t in pool],pool[0][0],alpha,key)
            for main,t in zip(r['tests'],alt['tests']):
                if main['reject'] is None:t['reject']=None
                t['changed']=None if main['reject'] is None else t['reject']!=main['reject']
                t['sign_flip']=bool(main.get('estimate') is not None and t.get('estimate') is not None and main['estimate']*t['estimate']<0)
