"""Source and slide checks. Matching a quotation never implies semantic support."""
import csv
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

NUMBER = re.compile(
    r'(?<![A-Za-z0-9_.])(?:[<>≤≥±+\-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?|[+\-]?\.\d+)'
    r'(?:\s*(?:percentage points?|个百分点|%|‰|°[CF]|(?:k|M|G|m|µ|μ|n)?(?:Hz|Pa|W|V|J|A|mol|g|m|s|L|B)(?:/[a-zA-Z]+)?\b|倍|秒|分钟|小时|天|年|个|例|组))?'
)
REF = re.compile(r'(?i)(图|表|式|fig(?:ure)?|table|eq(?:uation)?)\.?\s*\(?([sS]?\d+(?:[.\-]\d+)*)(?:(?:\s*\()?([a-z])(?![a-z])\)?)?')


def norm(t):
    return unicodedata.normalize('NFKC',str(t)).replace('−','-').replace('\u00ad','')


def compact(t):
    return re.sub(r'\s+', '', norm(t))


def measures(t):
    return {compact(x.group()) for x in NUMBER.finditer(norm(t))}


def refs(t):
    for kind, n, p in REF.findall(norm(t).lower()):
        yield ('fig' if kind.startswith(('f','图')) else 'tab' if kind.startswith(('t','表')) else 'eq',n,p)


def claims(s):
    yield 'title', s.get('title','')
    for i, pt in enumerate(s.get('points',[])):
        yield f'points.{i}', pt
    for k,v in s.get('edits',{}).items():
        if isinstance(v,str):
            yield 'edits.'+k, v
        else:
            yield 'edits.'+k, v.get('replace',v.get('text',v.get('caption','')))
    if s.get('caption'):
        yield 'caption',s['caption']
    for k in ('notes','transition'):
        if s.get(k):
            yield k, s[k]
    if s.get('image'):
        yield 'image', s['image'].get('caption','')
    for i,row in enumerate(s.get('table',[])):
        yield f'table.{i}', ' | '.join(map(str,row))
    if s.get('chart'):
        c=s['chart']
        if c.get('unit'):
            yield 'chart.unit',c['unit']
        yield 'chart.categories', ' | '.join(map(str,c.get('categories',[])))
        for i,series in enumerate(c.get('series',[])):
            yield f'chart.{i}', series['name']+' '+' '.join(map(str,series['values']))


def evaluate(plan, documents, root):
    errors, warnings, unknown, missing = [], [], [], []
    evidence, reverse, pages, rows = {}, defaultdict(list), [], []
    qa=dict(errors=errors,warnings=warnings,unverified=unknown,missing=missing)
    if not isinstance(plan.get('case_id'), (str,int)) or not str(plan['case_id']).strip():
        errors.append('case_id must match the original case')
    for name,doc in documents.items():
        if doc.get('status')=='missing':
            missing.append(name)
        elif doc.get('status')=='failed':
            unknown.append(f"{name}: {doc.get('error','extraction failed')}")
        warnings.extend(f'{name}: {m}' for m in doc.get('warnings',[]))
    for ev in plan.get('evidence',[]):
        eid=ev['id']
        if not eid or eid in evidence:
            errors.append(f'duplicate/empty evidence id: {eid}')
            continue
        src=ev['source']
        num=ev.get('page')
        loc=ev.get('locator','')
        quote=ev.get('quote','')
        d=documents.get(src,{})
        pp=d.get('pages',[])
        status='unconfirmed'
        if not loc or not ev.get('kind'):
            errors.append(f'{eid}: specify exact locator and evidence kind')
        if src not in documents:
            missing.append(src)
            errors.append(f'{eid}: source not declared')
        elif type(num) is not int or num<1 or (pp and num>len(pp)):
            errors.append(f'{eid}: invalid physical page {num} of {len(pp)}')
        elif not pp:
            unknown.append(f'{eid}: page text unavailable')
        else:
            text=pp[num-1]
            q=compact(quote)
            if ev.get('visual_check'):
                status='visual_attestation'
                warnings.append(f'{eid}: verify image transcription against original crop')
            elif not q or q not in compact(text):
                alt=[i+1 for i,v in enumerate(pp) if q and q in compact(v)][:4]
                errors.append(f'{eid}: quote mismatch on p{num}, other hits {alt}')
            else:
                status='quote_matched'
                if len(q)<6:
                    warnings.append(f'{eid}: short quote, include comparison and conditions')
            for kind,n,panel in refs(loc):
                found=list(refs(text))
                if not any(k==kind and i==n for k,i,_ in found):
                    unknown.append(f'{eid}: {kind} {n} label not found on page {num}')
                elif panel and (kind,n,panel) not in found:
                    warnings.append(f'{eid}: inspect panel {panel} visually')
        evidence[eid]={**ev,'match':status,'sha256':d.get('sha256')}
    sids=set()
    ss=plan['slides']
    c=plan.get('constraints',{})
    if not ss:
        errors.append('empty storyboard')
    for key,ok in [('exact_slides',len(ss)==c.get('exact_slides')),('max_slides',len(ss)<=c.get('max_slides',len(ss))),('min_slides',len(ss)>=c.get('min_slides',0))]:
        if key in c and not ok:
            errors.append(f"{len(ss)} slides violates {key}={c[key]}")
    total=sum(s.get('seconds',0) for s in ss)
    if c.get('max_seconds') and total>c['max_seconds']:
        errors.append(f"{total}s exceeds budget {c['max_seconds']}s")
    for n,s in enumerate(ss,1):
        sid=s['id']
        if not sid or sid in sids:
            errors.append(f'empty/duplicate slide id {sid}')
        sids.add(sid)
        if not s.get('title') or not s.get('role'):
            errors.append(f'{sid}: specify role and title')
        ids=s.get('evidence',[])
        if not ids or not isinstance(ids,list) or any(i not in evidence for i in ids):
            errors.append(f'{sid}: missing or unresolved evidence {ids}')
            continue
        for eid in ids:
            reverse[eid].append(sid)
        notes=compact(s.get('notes',''))
        if not notes and c.get('notes',True):
            errors.append(f'{sid}: missing talk cue')
        elif notes and notes in compact(s['title']+' '.join(s.get('points',[]))):
            warnings.append(f'{sid}: cue repeats slide copy')
        if not s.get('seconds',0)>0:
            warnings.append(f'{sid}: missing duration')
        if n<len(ss) and not s.get('transition'):
            warnings.append(f'{sid}: missing link to next claim')
        if sum(bool(s.get(k)) for k in ['image','chart','table'])>1:
            errors.append(f'{sid}: only one primary visual per page')
        if s.get('image'):
            im=s['image']
            path=root/im['path']
            if not path.is_file():
                missing.append(str(path))
                errors.append(f'{sid}: image missing, remove or supply it')
            if im.get('evidence') not in ids or not im.get('caption'):
                errors.append(f'{sid}: caption and image evidence required')
        bindings=s.get('bindings',{})
        mapped={}
        for field, v in claims(s):
            default=[s['image']['evidence']] if field=='image' and s['image'].get('evidence') else ids
            links=bindings.get(field,default)
            if not links or not isinstance(links,list) or not set(links)<=set(ids):
                errors.append(f'{sid}/{field}: unresolved binding {links}')
                continue
            mapped[field]={'claim':v,'evidence':links}
            quotes='\n'.join(evidence[i].get('quote','') for i in links)
            labels=quotes+'\n'+'\n'.join(evidence[i]['locator'] for i in links)
            for k,idx,p in refs(v):
                if not any(kk==k and ii==idx and (not p or p==pp) for kk,ii,pp in refs(labels)):
                    errors.append(f'{sid}/{field}: unbound reference {k} {idx}{p}')
            numbers=measures(REF.sub('',norm(v)))-measures(quotes)
            if numbers:
                unknown.append(f'{sid}/{field}: check quantity, sign, unit or derivation {sorted(numbers)}')
            for i in links:
                ev=evidence[i]
                rows.append([n,sid,field,v,i,ev['source'],ev['page'],ev['locator'],ev['kind'],ev.get('condition',''),ev.get('quote',''),ev['match']])
        for k in set(bindings)-set(mapped):
            errors.append(f'{sid}: unknown field in bindings: {k}')
        pages.append(dict(page=n,id=sid,title=s['title'],role=s['role'],evidence=ids,claims=mapped,
                          uncertainty=s.get('uncertainty',[])))
    for i in set(evidence)-set(reverse):
        warnings.append(f'{i}: not used in deck')
    qa.update(slide_count=len(ss),seconds=total,mapped_pages=len(pages),
              quote_matches=sum(e['match']=='quote_matched' for e in evidence.values()),
              evidence_count=len(evidence))
    return qa,dict(pages=pages,evidence=evidence,reverse=reverse),rows


def save_csv(path,rows):
    with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow('page slide field claim evidence source physical_page locator kind condition quote match'.split())
        for row in rows:
            w.writerow(["'"+str(x) if str(x).lstrip().startswith(('=','+','-','@')) else x for x in row])
