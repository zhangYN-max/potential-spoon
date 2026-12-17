"""Index one real case, preserve its constraints and create a non-deliverable plan skeleton."""
import argparse
import json
from pathlib import Path
from rescue import unique
import sources

def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)

def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')

def discover(case):
    if not case:
        return {}
    root=case.resolve().parent
    found={}
    for name in ('case.json','task.md','material.json','artifacts/slide-workorder.json',
                 'artifacts/target-template.pptx','artifacts/starting-deck.pptx'):
        p=root/name
        if not p.is_file():
            options=list(root.rglob(p.name))
            if len(options)!=1:
                continue
            p=options[0]
        found[p.name]=p
    return found

def fingerprint(case):
    return {name:sources._digest(path) for name,path in discover(case).items()}

# Interpret only unambiguous structured constraints, leaving prose in the raw briefing.
def demands(order):
    aliases={'exact_slides':'exact_slides','slide_count':'exact_slides','total_slides':'exact_slides',
             'total_slide_count':'exact_slides','required_slide_count':'exact_slides',
             'target_slide_count':'exact_slides','max_slides':'max_slides','min_slides':'min_slides',
             'max_seconds':'max_seconds','time_limit_seconds':'max_seconds',
             'exact_seconds':'exact_seconds','total_seconds':'max_seconds','duration_seconds':'max_seconds',
             'time_budget_seconds':'max_seconds','time_minutes':'max_seconds','duration_minutes':'max_seconds',
             'audience':'audience','language':'language','mode':'mode','task_mode':'mode'}
    def walk(d,prefix=''):
        if not isinstance(d,dict):
            return
        for k,v in d.items():
            if k in aliases and type(v) in (int,float,str):
                if k.endswith('_minutes') and type(v) in (float,int):
                    v*=60
                yield (prefix+k,aliases[k],v)
            if k in ('constraints','requirements','delivery','presentation','brief','timing','slide_constraints'):
                yield from walk(v,prefix+k+'.')
    return list(walk(order))

def check(plan,case,base,qa,coverage):
    files=discover(case)
    if 'slide-workorder.json' not in files:
        return
    order=load(files['slide-workorder.json'])
    snapshot=coverage['workorder']={'declared':demands(order),'inputs':fingerprint(case),
                                    'mode':plan.get('mode'),'template_bound':False,'starter_bound':False}
    for path,key,val in snapshot['declared']:
        if key in ('mode','audience','language'):
            actual=plan.get('mode') if key=='mode' else plan.get('constraints',{}).get(key)
            if val!=actual:
                qa['warnings'].append(f'Check order.{path}={val!r} vs {actual!r}')
            continue
        if not isinstance(val,(float,int)):
            qa['warnings'].append(f'Read order.{path} manually: {val}')
            continue
        actual=len(plan['slides']) if key.endswith('slides') else coverage['planned_seconds']
        op=key.split('_')[0]
        ok={'min':actual>=val,'max':actual<=val,'exact':actual==val}[op]
        coverage['checks'].append(dict(norm='order.'+path,actual=actual,limit=val,relation=op,ok=ok))
        if not ok:
            qa['errors'].append(f'{actual} violates order.{path} ({op} {val} in slides/seconds)')
    for key,filename in [('template','target-template.pptx'),('starter','starting-deck.pptx')]:
        if filename not in files:
            continue
        match=plan.get(key) and (base/plan[key]).is_file() and sources._digest(base/plan[key])==snapshot['inputs'][filename]
        snapshot[key+'_bound']=bool(match)
        if not match:
            qa['unverified'].append('Check actual '+filename+' not used as '+key)
    if snapshot['template_bound']:
        other=plan.get('starter') and (base/plan['starter']).resolve()!=(base/plan['template']).resolve()
        snapshot['target_layout_pages']=[s['id'] for s in plan['slides'] if not other or not s.get('original') or s.get('relayout')]
        if not snapshot['target_layout_pages']:
            qa['unverified'].append('No target layout assigned. Verify if starter already matches target.')
    for s in plan['slides']:
        if s.get('seconds',0)<=0:
            qa['unverified'].append(s['id']+': allocate actual speaking time')
    if not plan.get('changes'):
        qa['unverified'].append('Record decisions and changes for this case')
    for sid in plan['sources']:
        if not plan.get('source_review',{}).get(sid):
            qa['unverified'].append(f'{sid}: document source coverage and any omissions in source_review')
    if not plan.get('mode'):
        qa['unverified'].append('Record exact requested mode')
    for key in ('task.md','material.json'):
        if key not in files:
            qa['warnings'].append('Check for embedded or differently named '+key)

def slim(inv):
    return {'size_pt':inv['size_pt'],'masters':[
        {'master':m['master'],'layouts':[
            {'layout':l['layout'],'name':l['name'],'slots':[
                [s['ph'],s['ph_type'].split(' (')[0],s['xywh_pt']]
                for s in l['shapes'] if 'ph' in s and not s['ph_type'].startswith(('FOOTER','DATE','SLIDE_NUMBER'))]}
            for l in m['layouts']]} for m in inv['masters']],
        'pages':[{'original':s['original'],'layout':s['layout'],'hidden':s['hidden'],
                  'objects':{'#'+str(o['id']):[o['name'],o.get('text','')[:90]] for o in s['shapes']}}
                 for s in inv['slides']]}

def allocate(weights,total):
    """Largest remainders preserve an integer total, with at least one second per page."""
    if not weights or type(total)!=int or total<len(weights) or any(w<=0 for w in weights):
        raise ValueError('positive weights, integer total >= page count')
    quota=[(total-len(weights))*w/sum(weights) for w in weights]
    times=[1+int(t) for t in quota]
    for i in sorted(range(len(quota)),key=lambda i:quota[i]%1,reverse=True)[:total-sum(times)]:
        times[i]+=1
    return times

def prepare(case,work):
    import run
    case,work=case.resolve(),work.resolve()
    info=load(case)
    files=discover(case)
    if work==case.parent or case.parent in work.parents:
        raise ValueError("Keep working files outside case inputs")
    work.mkdir(exist_ok=True,parents=True)
    if (work/'skeleton.json').exists():
        raise ValueError('Use a fresh intake directory')
    order=load(files['slide-workorder.json']) if 'slide-workorder.json' in files else {}
    facts=demands(info)+demands(order)
    limits={key:v for _,key,v in facts if key not in ('mode',) and (key in ('audience','language') or
            (type(v) in (int,float) and v>0))}
    mode=next((v for _,key,v in reversed(facts) if key=='mode'),'')
    plan=dict(case_id=info['case_id'],mode=mode,constraints=limits,sources={},source_review={},
              summary='',evidence=[],slides=[],changes=[],uncertainty=[],result_fields={})
    report=dict(contract=info.get('output_contract'),workorder=order,identified_limits=facts,environment=run.env(),
                files={},office={},read_next=['task.md','case.json','material.json','artifacts/slide-workorder.json'])
    roles={'target-template.pptx':'template','starting-deck.pptx':'starter'}
    for n,p in enumerate(sorted(case.parent.rglob('*')),1):
        if not p.is_file() or p.is_symlink():
            continue
        name=p.relative_to(case.parent).as_posix()
        label=f'F{n}'
        if p==case or p.name in ('slide-workorder.json','task.md'):
            report['files'][name]={'read_directly':True}
            continue
        doc=sources.extract(p,work)
        save(work/(label+'.json'),doc)
        report['files'][name]={'id':label,'pages':len(doc['pages']),'index':label+'.json',
                             'status':doc['status'],'warnings':doc['warnings'][:3]}
        if 'inventory' in doc:
            report['office'][label]=slim(doc['inventory'])
        if p.name in roles and files.get(p.name)==p:
            plan[roles[p.name]]=str(p)
        elif doc['status']!='failed':
            plan['sources'][label]=str(p)
            plan['source_review'][label]=''
    count=limits.get('exact_slides')
    if type(count)==int and 0<count<=200:
        total=limits.get('exact_seconds',limits.get('max_seconds'))
        times=allocate([1]*count,total) if type(total)==int and total>=count else [None]*count
        plan['slides']=[dict(id=f's{i+1}',title='',role='',evidence=[],points=[],seconds=t,notes='') for i,t in enumerate(times)]
    save(work/'intake.json',report)
    save(work/'skeleton.json',plan)
    print(json.dumps(dict(work=str(work),case_id=info['case_id'],contract=report['contract'],limits=facts,
                          files=report['files'],tools=report['environment']['tools'],
                          packages=report['environment']['packages']),ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',type=Path,default=Path('/input/case.json'))
    parser.add_argument('--work',type=Path,default=Path('/app/work/index'))
    args=parser.parse_args()
    prepare(args.case,args.work)
