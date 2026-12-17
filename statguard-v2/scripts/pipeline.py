import sys,json,shutil,warnings,time
from pathlib import Path
import numpy as np
import pandas as pd
import data, database
from design import prepare
from effects import summary
from inference import compute
from sensitivity import correct, alternatives
from evidence import freeze,risk,save,native,digest,inside,walk

def run(out,plan,base):
    start=time.monotonic()
    for name in ('source','code','figures','analysis'): (out/name).mkdir(exist_ok=True)
    plan.setdefault('alpha',.05)
    plan.setdefault('reps',1000)
    plan.setdefault('seed',42)
    if not 0<plan['alpha']<1 or not 200<=plan['reps']<=20000:raise ValueError('Review alpha or bootstrap reps (200..20000)')
    if not plan.get('analyses') or not plan.get('fields') or 'case_id' not in plan:raise ValueError('Need case_id, analyses and fields')
    root=(base/plan.get('root','.')).resolve()
    spec=plan['source']
    freeze(out,plan,root)
    raw,info=data.read_table(inside(out/'source',spec['path']),spec)
    raw.to_csv(out/'raw.csv',index=False)
    events,rows,charts,dbs=[],[],[],[]
    def step(stage,**kw):
        with (out/'execution.jsonl').open('a',encoding='utf8') as f:
            print(json.dumps(native(dict(stage=stage,elapsed=time.monotonic()-start,**kw)),ensure_ascii=False),file=f)
    step('read',rows=len(raw))
    calc=dict(case_id=plan['case_id'],source=spec,read=info,status='PARTIAL',analyses=rows,figures=charts,
              risks=events,databases=dbs,alpha=plan['alpha'],seed=plan['seed'])
    def checkpoint():
        calc['clarification_questions']=list(dict.fromkeys(x['question'] for x in events if x.get('question')))
        calc['requires_human_confirmation']=bool(calc['clarification_questions'])
        save(out/'calculation.json',calc)
    checkpoint()
    partial=False
    if 'sql' in info:
        calc['primary_database']=database.inspect_db(inside(out/'source',spec['path']),spec.get('joins',[]))
        for j in calc['primary_database']['joins']:
            if j['extra']:risk(events,'join','inspect grain before inference',j)
        import re
        if re.search(r'\bjoin\b',info['sql'],re.I) and not (plan.get('key') and spec.get('grain_basis')):
            raise data.Stop('Joined primary requires verified key and grain_basis. Inspect multiplicity first.')
    for i,s in enumerate(plan.get('databases',[])):
        rec=dict(path=s['path'],request=s)
        dbs.append(rec)
        try:
            path=inside(out/'source',s['path'])
            rec.update(database.inspect_db(path,s.get('joins',[])))
            ref,sql=database.fetch(path,s)
            rec['sql']=sql
            ref.to_csv(out/f'analysis/query_{i}.csv',index=False)
            mm=s.get('mapping') or {c:c for c in raw}
            rec.update(database.reconcile(raw,ref,mm,[k for k,v in plan['fields'].items() if v['type']=='numeric']))
            if not rec['matches']:
                partial=True
                risk(events,'disagreement','provisional primary only',rec['path'],'Reconcile source discrepancies before pooling?')
            for j in rec['joins']:
                if j['extra']:risk(events,'join','do not use expanded join for inference',j)
                if not j['agrees']:partial=True
        except Exception as e:
            rec['failed']=str(e)
            partial=True
            risk(events,'query_failure','continue on primary only',str(e),'Verify the database table, fields and access?')
        checkpoint()
    d,flow,log=data.clean(raw,plan,events)
    calc['flow']=flow
    calc['fields']=plan['fields']
    clustered={a.get('y') for a in plan['analyses'] if a.get('cluster') or a.get('id')}
    d.to_csv(out/'clean.csv')
    pd.DataFrame(log,columns=['row','field','raw','rule','action']).to_csv(out/'changes.csv',index=False)
    calc['overview']={}
    for k in d:
        v=d[k].dropna()
        if plan['fields'][k]['type']=='numeric':
            calc['overview'][k]=summary(v.to_numpy(float),len(d),plan['alpha'])
            if clustered:calc['overview'][k].pop('mean_ci',None)
        elif plan['fields'][k]['type'] in ('category','ordinal'):
            calc['overview'][k]=dict(counts=v.value_counts().to_dict(),proportions=v.value_counts(normalize=True).to_dict())
    step('clean',**flow)
    checkpoint()
    for i,a in enumerate(plan['analyses']):
        rid=f'A{i+1:02d}'
        r=dict(id=rid,plan=a,status='PARTIAL',tests=[],messages=[])
        rows.append(r)
        try:
            seed=plan['seed']+i
            f,groups=prepare(d,a,plan['fields'],flow,events)
            y=a['y']
            g=a.get('group')
            r.update(fields={k:plan['fields'][k] for k in f},unit=plan['fields'][y].get('unit') or 'unknown',
                     excluded_rows=d.index.difference(f.index).tolist(),analysis_file='analysis/'+rid+'.csv')
            f.to_csv(out/r['analysis_file'])
            if len(f)<len(d):
                risk(events,'missing','endpoint complete cases',dict(id=rid,excluded=r['excluded_rows']))
                if 1-len(f)/len(d)>a.get('stop_missing',.5) and a['kind']!='describe':
                    raise data.Stop('Excessive exclusions, review missing mechanism','INSUFFICIENT_DATA')
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                r.update(compute(f,groups,a,plan['alpha'],plan['reps'],np.random.default_rng(seed)))
                if r['assumptions'].get('shape_review'):
                    risk(events,'shape','do not change estimand to chase significance',rid,'Review small-sample skew and sensitivity?')
                if g:r['group_denominators']={v:dict(total=int((d[g]==v).sum()),valid=int((f[g]==v).sum())) for v in groups}
                else:r['denominator']=len(d)
                r['sensitivity']=alternatives(d,f,groups,a,r,plan,flow,seed,events)
                r['messages']+=sorted({str(w.message) for w in caught})
            for t in r['tests']:
                if not all(np.isfinite(t[k]) for k in ('p','statistic')):raise data.Stop('Invalid distribution or ties','NOT_APPLICABLE')
            r['status']='SUCCESS'
            if any(t.get('ci') is None or t['estimate'] is None or not np.isfinite(t['estimate']) or
                   any(v is None or not np.isfinite(v) for v in t['ci']) for t in r['tests']) or any('unavailable' in v for v in r['sensitivity'].values()):
                r['status']='PARTIAL'
                r['messages'].append('Review non-estimable effects, intervals or sensitivity')
            if plan.get('plots',True):
                try:
                    import figures
                    charts.append(figures.plot(f,a,r,out/f'figures/{rid}.png',seed))
                    if a['kind']=='ols':charts.append(figures.diagnostics(r,out/f'figures/{rid}_model.png'))
                except Exception as e:
                    r.update(status='PARTIAL')
                    risk(events,'plot','retain tables, fix figure',str(e))
        except Exception as e:
            r.update(status=getattr(e,'status','EXECUTION_ERROR'),tests=[])
            r['messages'].append(str(e))
            risk(events,'analysis_failure','withhold '+rid,str(e),f'Review {rid}: {e}?')
        step(rid,status=r['status'],messages=r['messages'])
        checkpoint()
    correct(rows,plan['alpha'])
    for r in rows:
        for name,alt in r.get('sensitivity',{}).items():
            for t in alt.get('tests',[]):
                if t['changed'] or t['sign_flip']:risk(events,'unstable','retain primary and qualify conclusion',dict(scenario=name,claim=t['claim']))
    if plan.get('plots',True):
        try:
            import figures
            chart=figures.forest([r for r in rows if r.get('n')],out/'figures/intervals.png',plan['alpha'])
            if chart:charts.append(chart)
        except Exception as exc:
            risk(events,'plot','review interval graphic',str(exc))
            partial=True
    calc['status']='PARTIAL' if partial or any(r['status']!='SUCCESS' for r in rows) else 'SUCCESS'
    step('completed',status=calc['status'])
    checkpoint()
    calc=native(calc)
    from interpretation import report
    (out/'report.md').write_text(report(calc),encoding='utf8')
    save(out/'guardrails.json',dict(risks=events,clarification_questions=calc['clarification_questions']))
    save(out/'evidence_registry.json',{k:v for k,v in walk(calc) if type(v) in (int,float)})
    save(out/'manifest.json',{p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob('*'))
                              if p.is_file() and p.name!='report.md' and '__pycache__' not in p.parts})
    return calc['status']
