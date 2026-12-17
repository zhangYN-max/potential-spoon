"""Offline stage runner. Inputs are data. A new invocation never mutates source materials."""
import sys, os, time, json, argparse, shutil, tempfile, copy, zipfile
from pathlib import Path
from datetime import datetime,timezone
sys.dont_write_bytecode=True
HOME=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HOME/'scripts'))
from intake import read, dump, discover, fields, corpus, environment
from office import sha, Package
import deck, audit, render, sources
VERSION='1.0.0'

def stamp():
    return datetime.now(timezone.utc).isoformat()

def jsonl(path,rows):
    path.write_text(''.join(json.dumps(r,ensure_ascii=False,default=str)+'\n' for r in rows),'utf8')

def issue(code,detail,level='FAIL',page=0):
    return dict(page=page,code=code,detail=str(detail),level=level)

def demo(work):
    sys.path.insert(0,str(HOME/'examples'))
    from make_template import make
    base=work/'example';base.mkdir(parents=True,exist_ok=True)
    for name in ('material.md','plan.json'):
        shutil.copyfile(HOME/'examples'/name,base/name)
    make(base/'template.pptx')
    return base/'plan.json'

def validate(plan,root,case):
    problems=[]
    if case and plan.get('case_id')!=case.get('case_id'):problems.append(issue('CASE_ID','Restore the original case_id and its type'))
    if plan.get('case_id') is None:raise ValueError('Missing case_id')
    if not isinstance(plan.get('sources'),dict) or not plan['sources']:raise ValueError('Need sources keyed by ID')
    if not plan.get('slides'):raise ValueError('Need nonempty slides. Complete the plan first.')
    if not plan.get('template') and plan.get('starter') and all(s.get('action')=='edit' for s in plan['slides']):
        plan['template']=plan['starter']
    if not plan.get('template') or not (root/plan['template']).is_file():raise FileNotFoundError('Missing template')
    try:Package(root/plan['template'])
    except Exception as ex:raise RuntimeError('INVALID_TEMPLATE '+str(ex)) from ex
    for n,p in enumerate(plan['slides'],1):
        if not p.get('kind') or not p.get('title'):raise ValueError('Missing title or kind on slide '+str(n))
        if not isinstance(p.get('body',[]),list):raise ValueError('body must be an array')
        if p.get('action') in ('edit','transfer') and (not plan.get('starter') or not p.get('original')):
            raise FileNotFoundError('Provide starter and original page')
        if p.get('action') in ('edit','transfer') and (p.get('body') or p.get('figures') or p.get('table') or p.get('chart')):
            problems.append(issue('IGNORED_COMPOSE_FIELDS','Source objects used. Apply edits explicitly.','WARNING',n))
    if plan.get('starter'):
        existing=Package(root/plan['starter'])
        seen={s.get('original') for s in plan['slides']}|{i for s in plan['slides'] for i in s.get('from_slides',[])}
        missing=set(range(1,len(existing.original)+1))-seen
        drops={d['page'] for d in plan.get('omissions',[]) if d.get('reason')}
        if missing-drops:problems.append(issue('UNACCOUNTED_SLIDES',sorted(missing-drops)))
    if not plan.get('evidence'):problems.append(issue('INSUFFICIENT_EVIDENCE','No evidence records'))
    if not plan.get('summary'):problems.append(issue('NO_SUMMARY','Add the bounded conclusion','UNVERIFIED'))
    return problems+audit.requirements(plan)

def contract_result(plan,case,result,problems):
    contract=case.get('output_contract',plan.get('output_contract',{}))
    provided=plan.get('result_fields',{})
    locked={'case_id','status','output_contract','issues','files'}
    for k,v in provided.items():
        if v is not None and k not in locked:
            if k in result and result[k]!=v:result.setdefault('generated',{})[k]=result[k]
            result[k]=v
    for k in fields(contract):
        if k and result.get(k) is None:
            result[k]=None
            problems.append(issue('CONTRACT_FIELD','Missing result_fields.'+k))
    if contract:result['output_contract']=contract
    if isinstance(contract,dict) and contract.get('type')=='object' and contract.get('properties'):
        try:
            import jsonschema
            schema=copy.deepcopy(contract)
            if '"$ref"' in json.dumps(schema):raise ValueError('Resolve schema references locally before validation')
            check={k:result[k] for k in schema['properties'] if k in result}
            for err in jsonschema.Draft202012Validator(schema).iter_errors(check):
                problems.append(issue('CONTRACT_TYPE',err.message[:240]))
        except Exception as ex:problems.append(issue('CONTRACT_SCHEMA',ex,'UNVERIFIED'))
    return result

def run_once(plan,root,work,dest,evidence,offsets,export,timeout):
    dest.mkdir(exist_ok=True,parents=True)
    spec=deck.build(plan,root,work,dest,evidence,offsets)
    dump(dest/'shape_spec.json',spec)
    chk=audit.verify(dest/'presentation.pptx',root/plan['template'],plan,spec)
    dump(dest/'template_report.json',chk)
    issues=spec['issues']+chk['issues']
    rr={'issues':[],'metrics':{},'pdf':None,'previews':[]};qa={'issues':[],'metrics':{}}
    if export:
        rr=render.render(dest/'presentation.pptx',dest,timeout)
        if rr.get('pdf'):qa=render.audit(dest/'presentation.pdf',spec)
        issues+=rr['issues']+qa['issues']
    else:issues.append(issue('NOT_RENDERED','Build only. Run full for PDF and previews','UNVERIFIED'))
    dump(dest/'render_report.json',dict(export=rr,readback=qa))
    return dict(dest=dest,spec=spec,issues=issues,metrics={**chk['metrics'],**rr['metrics'],**qa['metrics']},export=rr)

def rank(t):
    return (not bool(t['export'].get('pdf')),)+tuple(sum(i['level']==v for i in t['issues']) for v in ('FAIL','UNVERIFIED','WARNING'))

def offsets_for(t,offsets):
    fixes=dict(offsets)
    for i in t['issues']:
        if i['code'] not in ('PDF_TEXT_OVERFLOW','PDF_TEXT_MISSING','TEXT_OVERFLOW') or not i.get('shape'):continue
        n=i['page'];k=i['shape'];page=t['spec']['slides'][n-1]
        if page['action']!='compose':continue
        s=next((s for s in page['shapes'] if s['name']==k),None)
        if s and s['kind'] in ('body','title','caption') and s['size']>t['spec']['style']['min_'+s['kind']]:
            fixes[n,k]=offsets.get((n,k),0)+2
    return fixes

def publish(t,out):
    d=t['dest']
    for f in d.rglob('*'):
        if f.is_file():
            dst=out/f.relative_to(d)
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(f,dst)

def execute(path,work,out,stage,timeout):
    start=time.monotonic();log=[];case={};plan={};issues=[];root=path.parent
    def event(action,**info):
        log.append(dict(time=stamp(),event=action,**info));jsonl(out/'run_log.jsonl',log)
    plan=read(path)
    if plan.get('case_file'):case=read(root/plan['case_file'])
    cid=case.get('case_id',plan.get('case_id'))
    dump(out/'result.json',dict(case_id=cid,status='PARTIAL',stage='intake',uncertainty=['No finished deck yet']))
    event('start',case_id=cid,version=VERSION,stage=stage,plan=sha(path.read_bytes()))
    issues+=validate(plan,root,case)
    data,hashes,errors=corpus(plan,root,work)
    issues+=errors
    evidence=sources.check(plan,data)
    issues+=evidence['issues']
    dump(out/'evidence_map.json',evidence)
    dump(out/'slide_plan.json',plan)
    event('sources',files=len(hashes),metrics=evidence['metrics'])
    base=Path(tempfile.mkdtemp(prefix='pass-',dir=work))
    best=run_once(plan,root,work,base/'0',evidence,{},stage!='build',timeout)
    publish(best,out)
    event('draft',metrics=best['metrics'],issues=len(best['issues']))
    repairs=[];offsets={}
    for i in range(1,1+min(2,best['spec']['style']['repairs'])):
        if stage=='build' or not best['export'].get('pdf'):break
        new=offsets_for(best,offsets)
        if new==offsets:break
        try:
            cand=run_once(plan,root,work,base/str(i),evidence,new,True,timeout)
            accept=rank(cand)<rank(best)
            repairs.append(dict(attempt=i,changes=[dict(page=p,shape=s,delta_pt=-d) for (p,s),d in new.items()],
                before=best['issues'],after=cand['issues'],accepted=accept))
            if not accept:break
            best=cand;offsets=new;publish(best,out)
        except Exception as ex:
            repairs.append(dict(attempt=i,accepted=False,error=str(ex)));break
    jsonl(out/'repair_log.jsonl',repairs)
    issues+=best['issues'];spec=best['spec'];slides=spec['slides']
    # In migrated pages, audit actual visible text as well as the supplied narrative.
    if any(s['action']!='compose' for s in slides):
        actual=copy.deepcopy(plan)
        for a,s in zip(actual['slides'],slides):
            if s['action']=='compose':continue
            a.pop('bindings',None)
            a['body']=[o['text'] for o in s['shapes'] if o['kind'] not in ('title','footer') and o['text']]
            a['notes']=s['notes'].split('\n[')[0]
        evidence['readback']=sources.check(actual,data)
        issues.extend(i for i in evidence['readback']['issues'] if i not in issues)
        dump(out/'evidence_map.json',evidence)
    (out/'speaker_notes.md').write_text('\n\n'.join(f"## {s['page']}  {s['title']}\n\n{s['notes']}" for s in slides)+'\n','utf8')
    metrics={**best['metrics'],**evidence['metrics'],'seconds_planned':sum(s.get('seconds') or 0 for s in slides),
             'repair_passes':len(repairs),'elapsed_seconds':round(time.monotonic()-start,3)}
    pages=[dict(page=s['page'],kind=p['kind'],title=p['title'],claim=p.get('claim'),refs=e['refs'],layout=s['layout'],seconds=s['seconds'],
                notes=s['notes'],uncertainty=e['uncertainty'],deviations=[i for i in issues if i['page']==s['page']])
           for s,p,e in zip(slides,plan['slides'],evidence['pages'])]
    files=dict(pptx='presentation.pptx',pdf=best['export'].get('pdf'),previews=best['export']['previews'],
        audit='quality_report.json',evidence='evidence_map.json',notes='speaker_notes.md',template='template_report.json',
        version='manifest.json',render='render_report.json',repair='repair_log.jsonl',run='run_log.jsonl',plan='slide_plan.json')
    result=dict(case_id=cid,status='PARTIAL',summary=plan.get('summary'),files=files,slides=pages,
        sources=hashes,source_review=plan.get('source_review'),uncertainty=plan.get('uncertainty',[]),
        changes=plan.get('changes',[])+spec['changes']+repairs,metrics=metrics,requirements=plan.get('requirements',[]),
        constraints=plan.get('constraints',{}),review=plan.get('review',[]),issues=issues)
    contract_result(plan,case,result,issues)
    if any(i['code']=='MISSING_INPUT' for i in issues):status='MISSING_INPUT'
    elif not plan.get('evidence'):status='INSUFFICIENT_EVIDENCE'
    elif not best['export'].get('pdf'):status='RENDER_FAILED' if stage!='build' else 'PARTIAL'
    elif any(i['level']=='FAIL' for i in issues):status='VALIDATION_FAILED'
    elif any(i['level']=='UNVERIFIED' for i in issues):status='PARTIAL'
    else:status='SUCCESS'
    result['status']=status
    event('finish',status=status,metrics=metrics)
    dump(out/'quality_report.json',dict(metrics=metrics,issues=issues,limits=evidence['limits'],status=status))
    dump(out/'result.json',result)
    manifest=dict(version=VERSION,environment=environment(),sources=hashes,plan_sha256=sha(path.read_bytes()),case_id=cid,
        code={p.name:sha(p.read_bytes()) for p in sorted((HOME/'scripts').glob('*.py'))},
        engine=best['export'].get('engine'),versions=best['export'].get('versions'),
        sha256={p.relative_to(out).as_posix():sha(p.read_bytes()) for p in sorted(out.rglob('*')) if p.is_file() and p.name!='manifest.json'})
    dump(out/'manifest.json',manifest)
    return dict(status=status,case_id=cid,metrics=metrics,issues=issues[:12],result=str(out/'result.json'))

def recheck(path,out):
    manifest=read(out/'manifest.json');plan=read(path);spec=read(out/'shape_spec.json')
    diffs=[p for p,h in manifest['sha256'].items() if not (out/p).is_file() or sha((out/p).read_bytes())!=h]
    if sha(path.read_bytes())!=manifest['plan_sha256']:diffs.append('plan')
    for key,entry in manifest['sources'].items():
        f=path.parent/entry['path']
        if not f.exists() or sha(f.read_bytes())!=entry['sha256']:diffs.append(key)
    checks=audit.verify(out/'presentation.pptx',path.parent/plan['template'],plan,spec)
    pdf=render.audit(out/'presentation.pdf',spec)
    issues=checks['issues']+pdf['issues']
    with tempfile.TemporaryDirectory() as td:
        data,_,errors=corpus(plan,path.parent,Path(td))
        issues+=errors+sources.check(plan,data)['issues']
    prior=read(out/'result.json')['status']
    ok=not diffs and prior=='SUCCESS' and not any(i['level']!='WARNING' for i in issues)
    return dict(status='SUCCESS' if ok else 'VALIDATION_FAILED',prior=prior,changed=diffs,issues=issues,metrics=checks['metrics'])

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=Path('/input/case.json'))
    parser.add_argument('--work',type=Path,default=Path('/app/work/scholar'))
    parser.add_argument('--output',type=Path,default=Path('/app/output'))
    parser.add_argument('--stage',choices=('inspect','build','full','verify','preflight'),default='full')
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--timeout',type=int,default=100)
    a=parser.parse_args()
    work=a.work.resolve();out=a.output.resolve();path=a.input.resolve()
    if a.stage=='preflight':print(json.dumps(environment(),indent=2));return 0
    if work==out or out in work.parents:parser.error('work must be outside output')
    work.mkdir(exist_ok=True,parents=True)
    if a.demo:path=demo(work)
    if a.stage=='inspect':res=discover(path,work)
    elif a.stage=='verify':res=recheck(path,out)
    else:
        out.mkdir(exist_ok=True,parents=True)
        if any(out.iterdir()):parser.error('Use a fresh output directory for each revision; keep the previous result for comparison.')
        try:res=execute(path,work,out,a.stage,a.timeout)
        except Exception as e:
            cid=None
            try:cid=read(path).get('case_id')
            except Exception:pass
            status='MISSING_INPUT' if isinstance(e,FileNotFoundError) else 'INVALID_TEMPLATE' if 'INVALID_TEMPLATE' in str(e) else 'EXECUTION_FAILED'
            res=dict(case_id=cid,status=status,error=type(e).__name__+': '+str(e),files=[f.name for f in out.iterdir() if f.name!='result.json'],
                     uncertainty=['Incomplete execution. Inspect saved files and correct inputs before retrying.'])
            dump(out/'result.json',res)
            if os.getenv('SCHOLAR_DEBUG'):raise
    print(json.dumps(res,ensure_ascii=True,indent=2))
    return 0 if res.get('status','SUCCESS')=='SUCCESS' else 2
if __name__=='__main__':sys.exit(main())
