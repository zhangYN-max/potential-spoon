"""Small, offline checks for the case contract, input coverage and page budget."""
from pathlib import Path
import json
import re
import evidence
from collections import Counter


def check_plan(plan):
    """Reject structural mistakes before loading large inputs. No schema downloads."""
    if not isinstance(plan,dict):
        raise ValueError("plan must be an object")
    schema=Path(__file__).resolve().parents[1]/'schemas'/'plan.schema.json'
    if schema.exists():
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            pass
        else:
            validator=Draft202012Validator(json.loads(schema.read_text(encoding="utf8")))
            problems=[]
            for e in validator.iter_errors(plan):
                problems.append(f"{e.json_path}: {e.message[:180]}")
                if len(problems)==6:
                    break
            if problems:
                raise ValueError("plan schema: "+" | ".join(problems))
    for key,typ in (("slides",list),("evidence",list),("sources",dict)):
        if not isinstance(plan.get(key),typ):
            raise ValueError(f"Missing or invalid field {key}")
    for s in plan['slides']:
        if not isinstance(s,dict) or not s.get("id") or not isinstance(s.get('title'),str):
            raise ValueError("Each slide needs an id and a title")
        if not isinstance(s.get('evidence'),list):
            raise ValueError(str(s['id'])+": expected an evidence array")


def check_marks(slides,index,qa):
    """Check selected coordinates, not just the multiset of quantities on a row."""
    audit=[]
    for s in slides:
        page=next((p for p in index['pages'] if p['id']==s['id']),None)
        if page is None:
            continue
        for mark in s.get('marks',[]):
            result=dict(slide=s['id'],spec=mark,verified=False)
            audit.append(result)
            try:
                cell='cell' in mark
                if cell==('series_point' in mark):
                    raise ValueError('use exactly one coordinate')
                i,j=mark['cell' if cell else 'series_point']
                if type(i)!=int or type(j)!=int or min(i,j)<0:
                    raise ValueError('coordinate must be nonnegative integers')
                field=('table.' if cell else 'chart.')+str(i)
                value=s['table'][i][j] if cell else s['chart']['series'][i]['values'][j]
                result.update(field=field,observed=value)
                if evidence.compact(value)!=evidence.compact(mark['value']):
                    raise ValueError(f"expected {mark['value']} at {field}/{j}, got {value}")
                eid=mark['evidence']
                entry=index['evidence'][eid]
                if eid not in page['claims'][field]['evidence']:
                    raise ValueError(f"{eid} not bound to {field}")
                frag=mark['fragment']
                if not evidence.compact(frag) or evidence.compact(frag) not in evidence.compact(entry['quote']):
                    raise ValueError(f"anchor absent from quote {eid}")
                unit=''
                if cell:
                    unit=evidence.header_unit(s['table'][0][j])
                else:
                    unit=evidence.header_unit(s['chart'].get('unit',''))
                tokens=evidence.measures(value,unit)
                if not tokens or not tokens <= (evidence.measures(frag) | evidence.cell_tokens(entry,frag)):
                    raise ValueError(f"include number and unit in source fragment for {eid}")
                result['verified']=entry['match']=='quote_matched'
                if not result['verified']:
                    qa['unverified'].append(f"{s['id']}/{field}/{j}: inspect source visually")
            except (KeyError,IndexError,ValueError,TypeError) as exc:
                qa['errors'].append(f"{s['id']}: value anchor {mark}: {exc}")
    qa.update(mark_count=len(audit),verified_marks=sum(m['verified'] for m in audit))
    return audit


def budget(plan,case,docmap,index,qa):
    """Check copied structured constraints independently and index task requirements."""
    c=plan.get('constraints',{})
    slides=plan['slides']
    index['value_anchors']=check_marks(slides,index,qa)
    count=len(slides)
    seconds=sum(s.get("seconds",0) for s in slides)
    checks=[]
    tests={'exact_slides':(count,'='),'max_slides':(count,'<='),'min_slides':(count,'>='),
           'max_seconds':(seconds,'<='),'exact_seconds':(seconds,'=')}
    for source,limits in [('case',case),('case.constraints',case.get('constraints')),('plan',c)]:
        if not isinstance(limits,dict):
            continue
        for k,(value,relation) in tests.items():
            limit=limits.get(k)
            if type(limit) not in (int,float):
                continue
            ok={'=':value==limit,'<=':value<=limit,'>=':value>=limit}[relation]
            checks.append(dict(norm=f'{source}.{k}',actual=value,relation=relation,limit=limit,ok=ok))
            if not ok:
                msg=f"{value} violates {source}.{k}={limit}"
                if not (source=='plan' and k!='exact_seconds'):
                    qa['errors'].append(msg)
        if source!='plan':
            for k in ['audience','language']:
                if limits.get(k) and limits[k]!=c.get(k):
                    qa['warnings'].append(f"Confirm {source}.{k} vs plan ({c.get(k)})")
            for k in ['template','starter']:
                if isinstance(limits.get(k),str) and limits[k] and not plan.get(k):
                    qa['unverified'].append(f"Check specified {source}.{k}: omitted from plan")
    by_slide={s['id']:s for s in index['pages']}
    refs={}
    for name,doc in docmap.items():
        es=[eid for eid,e in index['evidence'].items() if e['source']==name]
        used=[s['id'] for s in index['pages'] if set(s['evidence']).intersection(es)]
        refs[name]=dict(physical_pages=len(doc['pages']),pages_cited=sorted(set(
            e['page'] for e in index['evidence'].values() if e['source']==name
            and type(e.get('page')) is int and index['reverse'].get(e.get('id')))),
            used_on=used,review=plan.get('source_review',{}).get(name))
    requirements=[]
    for item in plan.get('requirements',[]):
        sid=item['slide']
        claim=by_slide.get(sid,{}).get('claims',{}).get(item['field'])
        linked=bool(claim and claim['claim'] and set(item['evidence'])<=set(claim['evidence']))
        requirements.append({**item,'linked':linked,'observed':claim['claim'] if claim else None})
        if not linked:
            qa['errors'].append(f"Unmet requirement {item['need']}: check {sid}/{item['field']} and bindings")
    for name in c.get('required_sources',[]):
        if not refs.get(name,{}).get('used_on'):
            qa['errors'].append('No page uses required source '+name)
    for role in c.get('required_roles',[]):
        if not any(s.get('role')==role for s in slides):
            qa['errors'].append('Missing required slide role '+role)
    cursor=0
    timeline=[]
    for s in slides:
        n=s.get('seconds',0)
        text=s.get('notes','')+" "+s.get('transition','')
        length=len(re.findall(r'[\u3400-\u9fff]|[a-zA-Z0-9]+',text))
        timeline.append(dict(id=s['id'],role=s.get('role'),title=s['title'],
                             start_s=cursor,end_s=cursor+n,seconds=n,cue_words_or_hanzi=length))
        if n>0 and length>n*5:
            qa['warnings'].append(s['id']+': long notes vs planned duration, rehearse or separate Q&A')
        cursor+=n
    for title,n in Counter(s['title'] for s in slides).items():
        if n>1:
            qa['warnings'].append(f"Check duplicated claim on {n} pages: {title[:60]}")
    if not str(plan.get('summary','')).strip():
        qa['unverified'].append('Write main_result in plan.summary')
    for s in slides:
        if s.get('original') and not plan.get('starter'):
            qa['errors'].append(f"{s['id']}: original requires starter")
        if s.get('original') and not s.get('edits') and s.get('points'):
            qa['warnings'].append(f"{s['id']}: points only document original text. Confirm no edit was intended.")
    return dict(checks=checks,requirements=requirements,source_coverage=refs,
                value_anchors=index['value_anchors'],
                timeline=timeline,planned_seconds=cursor,
                scope='Structural coverage of declared requirements only. Inspect claims and all original inputs.')


def describe(result, contract, findings):
    """Check common non-schema contracts offline. Never infer field values from their descriptions."""
    def simple_type(k,v,t):
        tp={'string':str,'str':str,'array':list,'list':list,'dict':dict,'object':dict,
            'boolean':bool,'bool':bool,'integer':int,'int':int,'number':(int,float)}.get(str(t).lower())
        if tp and v is not None and (not isinstance(v,tp) or (type(v) is bool and tp is not bool)):
            findings.append(f"output_contract: {k} must be {t}, got {type(v).__name__}")
    if isinstance(contract,dict) and 'properties' in contract:
        return
    items=contract.get('fields',contract.get('required_fields',contract)) if isinstance(contract,dict) else contract
    if isinstance(items,dict):
        items=[dict(name=k,type=v.get('type') if isinstance(v,dict) else v) for k,v in items.items()]
    if isinstance(items,list):
        for x in items:
            if isinstance(x,dict):
                k=x.get('name') or x.get('key') or x.get('field')
                if k in result:
                    simple_type(k,result[k],x.get('type'))


def sign_template(out,save):
    load=lambda p:json.loads((out/p).read_text(encoding='utf-8-sig'))
    report,run=load("render_report.json"),load("run_report.json")
    if not report.get('rendered') or not report.get('pdf_sha256'):
        raise ValueError('Need a real inspected export before review')
    if save.exists() or save.suffix.lower()!='.json':
        raise ValueError('Use a new .json file for the visual review')
    data={k:report[k] for k in ('pptx_sha256','pdf_sha256')}
    data.update(pages={s['id']:'' for s in report['slides']},reviewer='',renderer=report.get('renderer'),
                warning_review='',issues=[],resolved={})
    save.parent.mkdir(parents=True,exist_ok=True)
    save.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(dict(file=str(save),warnings=run['warnings'],unverified=run['unverified'],
                          errors=run['errors'],instruction='View every preview and verify its claims before filling pages.'),
                     ensure_ascii=False))
