"""Source and slide checks. Matching a quotation never implies semantic support."""
import csv
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal, DecimalException, localcontext, ROUND_HALF_UP
from pathlib import Path

# Keep SI units case-sensitive. Unicode \b misses the boundary between ms and 的.
UNIT = (
    r'(?:个百分点|percentage\s+points?(?![A-Za-z])|pp(?![A-Za-z])|%|‰|°[CF]|'
    r'(?:[kMGTcmμnp]?)(?:Hz|Pa|W|V|J|A|mol|g|m[23]?|s|L|B|b|F|N|K|Ω|eV|h|l|dB|bps)'
    r'(?:/[a-zA-Zμ]+[23]?)?(?![A-Za-z])|(?:min|hr|fps|rpm)(?![A-Za-z])|'
    r'纳秒|微秒|毫秒|秒|分钟|小时|天|周|个月|年|摄氏度|千克|公斤|毫克|微克|克|'
    r'千米|公里|厘米|毫米|微米|纳米|米|毫升|升|千瓦|瓦|倍|个|例|组|人|次|项|名|种|条|份)'
)
SCALAR = r'(?:[+\-]\s*)?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
NUMBER = re.compile(r'(?<![A-Za-z0-9_.])(?:[<>≤≥±]\s*)?('+SCALAR+r')(?:\s*('+UNIT+r'))?')
REF = re.compile(r'(?i)(图|表|式|(?<![a-z])(?:fig(?:ure)?s?|tables?|eq(?:uation)?s?))\.?\s*\(?'
                 r'(s?\d+(?:[.\-]\d+)*)(?:(?:\s*\()?([a-z])(?![a-z])\)?)?')


def norm(t):
    return unicodedata.normalize('NFKC',str(t)).replace('−','-').replace('\u00ad','')


def compact(t):
    return re.sub(r'\s+', '', norm(t))


def measures(t, default_unit=''):
    """A figure/table identifier is never itself a measured quantity."""
    text=REF.sub(' ',norm(t))
    return {compact(x.group())+('' if x[2] else default_unit) for x in NUMBER.finditer(text)}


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
    for k in ('notes','transition','source_line'):
        if s.get(k):
            yield k, s[k]
    for k in ('image','image2'):
        if s.get(k):
            yield k, s[k].get('caption','')
    if isinstance(s.get('flow'),list):
        for i,step in enumerate(s['flow']):
            yield f'flow.{i}', step
    for i,row in enumerate(s.get('table',[])):
        yield f'table.{i}', ' | '.join(map(str,row))
    if s.get('chart'):
        c=s['chart']
        if c.get('unit'):
            yield 'chart.unit',c['unit']
        yield 'chart.categories', ' | '.join(map(str,c.get('categories',[])))
        for i,series in enumerate(c.get('series',[])):
            yield f'chart.{i}', series['name']+' '+' '.join(map(str,series['values']))


def header_unit(label):
    """Inherit an explicit unit like 'ms' or 'Latency (ms)' for bare cells."""
    label=norm(label).strip()
    m=re.search(r'[\[(]\s*('+UNIT+r')\s*[\])]$',label)
    if m:
        return compact(m[1])
    return compact(label) if re.fullmatch(UNIT,label) else ''


def claim_values(s,field,v):
    if field=='source_line':  # may contain page numbers, dates or DOI components
        return set()
    if field.startswith('table.') and field!='table.0':
        cells=s['table'][int(field.split('.')[1])]
        header=s['table'][0]
        return set().union(*(measures(x,header_unit(header[i]) if i<len(header) else '')
                             for i,x in enumerate(cells)))
    if re.fullmatch(r'chart\.\d+',field):
        series=s['chart']['series'][int(field.split('.')[1])]
        unit=header_unit(s['chart'].get('unit',''))
        return measures(series['name']).union(*(measures(x,unit) for x in series['values']))
    return measures(v)


def check_alignment(s,field,quotes):
    """Flag permutations only for literal, unambiguous label/value pairs."""
    if field.startswith('table.') and field!='table.0':
        labels=s['table'][0]
        cells=s['table'][int(field.split('.')[1])]
        units=map(header_unit,labels)
    elif re.fullmatch(r'chart\.\d+',field):
        labels=s['chart']['categories']
        cells=s['chart']['series'][int(field.split('.')[1])]['values']
        units=[header_unit(s['chart'].get('unit',''))]*len(cells)
    else:
        return
    pairs=[]
    for label,cell,unit in zip(labels,cells,units):
        name=re.sub(r'\s*[\[(].*?[\])]$','',norm(label)).strip()
        if not name or not NUMBER.fullmatch(norm(cell).strip()):
            continue
        token=next(iter(measures(cell,unit)),None)
        pattern=r'(?<![A-Za-z0-9])'+re.escape(name)+r'\s*[:=]?\s*'
        original=set()
        for match in re.finditer(pattern,quotes):
            number=NUMBER.match(quotes,match.end())
            if number:
                original.add(compact(number[0]))
        if len(original)==1:
            pairs.append((name,token,original.pop()))
    if len(pairs)>1 and {p[1] for p in pairs}=={p[2] for p in pairs}:
        for name,current,expected in pairs:
            if current!=expected:
                yield f'check label/value alignment: {name} has {current}, quote has {expected}'


def quantity(value):
    """Parse a finite value, retaining its original display precision for matching."""
    m=NUMBER.fullmatch(norm(value).strip())
    if not m or m.start(1)!=0:
        raise ValueError(f'expected signed scalar with optional unit: {value}')
    number=Decimal(compact(m[1]).replace(',',''))
    return number,compact(m[2] or ''),compact(m[0])


def verify_derivation(d,links,values,evidence,record):
    """Only allow paired operations. No formula parsing or execution."""
    inputs=[]
    for role in ('baseline','comparison'):
        item=d.get(role)
        if not isinstance(item,dict) or item.get('evidence') not in links:
            raise ValueError(f'{role} evidence must be bound to this field')
        eid=item['evidence']
        number,unit,token=quantity(item.get('value'))
        ev=evidence[eid]
        if token not in measures(ev.get('quote','')):
            raise ValueError(f'{role} {token} absent from {eid} quote')
        inputs.append((number,unit,eid))
    (a,ua,ia),(b,ub,ib)=inputs
    if ia==ib:
        raise ValueError('baseline and comparison need distinct evidence IDs')
    if ua!=ub:
        raise ValueError(f'input unit mismatch {ua} vs {ub}')
    shown,unit,token=quantity(d.get('result'))
    op=d.get('op')
    with localcontext() as ctx:
        ctx.prec=100
        if op=='difference':
            if ua=='%' or unit!=ua:
                raise ValueError('difference requires same units; use percentage_points for %')
            calc=b-a
            formula='comparison - baseline'
        elif op=='percentage_points':
            if ua!='%' or unit not in ('个百分点','percentagepoint','percentagepoints','pp'):
                raise ValueError('percentage_points needs % inputs and a percentage point result')
            calc=b-a
            formula='comparison (%) - baseline (%)'
        elif op=='relative_percent':
            if unit!='%' or a<=0:
                raise ValueError('relative_percent needs a positive baseline and % result')
            calc=(b-a)*100/a
            formula='(comparison - baseline) * 100 / baseline'
        else:
            raise ValueError(f'unknown operation {op}')
        rounded=calc.quantize(shown,rounding=ROUND_HALF_UP)
    record.update(formula=formula,calculated=str(calc),rounded=str(rounded),
                  rounding='ROUND_HALF_UP',unit=unit)
    if rounded!=shown or rounded.is_signed()!=shown.is_signed():
        raise ValueError(f'expected {rounded}{unit}, got {token}')
    if token not in values:
        raise ValueError(f'derived result {token} missing from target field')
    return token,all(evidence[i]['match']=='quote_matched' for i in (ia,ib))


def evaluate(plan, documents, root):
    errors, warnings, unknown, missing = [], [], [], []
    evidence, reverse, pages, rows = {}, defaultdict(list), [], []
    coverage=defaultdict(list)
    used_sources=set()
    page_values={}
    derivation_count=verified_count=0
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
                # A literal substring can still truncate a sign, digit or unit.
                if (src,num) not in page_values:
                    page_values[src,num]=measures(text)
                truncated=measures(quote)-page_values[src,num]
                if truncated:
                    status='unconfirmed'
                    unknown.append(f'{eid}: inspect quote boundaries for {sorted(truncated)}')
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
        if sum(bool(s.get(k)) for k in ['image','chart','table','flow'])>1:
            errors.append(f'{sid}: only one primary visual per page')
        if 'flow' in s:
            flow=s['flow']
            if not isinstance(flow,list) or not 2<=len(flow)<=6 or not all(
                    isinstance(x,str) and x.strip() for x in flow):
                errors.append(f'{sid}: flow needs 2-6 nonempty strings')
        if s.get('image2') and not s.get('image'):
            errors.append(f'{sid}: image2 requires image')
        for key in ('image','image2'):
            im=s.get(key)
            if not im:
                continue
            path=root/im['path']
            if not path.is_file():
                missing.append(str(path))
                errors.append(f'{sid}/{key}: image missing, remove or supply it')
            if im.get('evidence') not in ids or not im.get('caption'):
                errors.append(f'{sid}/{key}: caption and image evidence required')
        bindings=s.get('bindings',{})
        mapped={}
        field_values={}
        inherited=[]
        for field, v in claims(s):
            picture=s.get(field) if field in ('image','image2') else None
            if field.startswith('edits.'):
                edit=s['edits'][field[6:]]
                if isinstance(edit,dict) and edit.get('image'):
                    picture=edit
            default=[picture['evidence']] if picture and picture.get('evidence') else ids
            links=bindings.get(field,default)
            if not links or not isinstance(links,list) or any(i not in ids for i in links):
                errors.append(f'{sid}/{field}: unresolved binding {links}')
                continue
            if picture and picture.get('evidence') not in links:
                errors.append(f'{sid}/{field}: binding excludes image evidence')
            mapped[field]={'claim':v,'evidence':links}
            # An incidental cross-reference in the quoted text cannot override
            # a specific locator. Check the crop's own evidence for image labels.
            labels=[]
            for i in default if picture else links:
                labels.extend(list(refs(evidence[i].get('locator',''))) or
                              list(refs(evidence[i].get('quote',''))))
            for k,idx,p in refs(v):
                if not any(kk==k and ii==idx and (not p or p==pp) for kk,ii,pp in labels):
                    errors.append(f'{sid}/{field}: unbound reference {k} {idx}{p}')
            field_values[field]=claim_values(s,field,v)
            explicit=field in bindings or picture or len(ids)==1
            if not explicit and len({evidence[i]['source'] for i in links})>1 and compact(v):
                inherited.append(field)
            for i in links:
                ev=evidence[i]
                if compact(v):
                    used_sources.add(ev['source'])
                    if explicit and field!='source_line':
                        coverage[i].append(dict(slide=sid,field=field))
                rows.append([n,sid,field,v,i,ev['source'],ev['page'],ev['locator'],ev['kind'],ev.get('condition',''),ev.get('quote',''),ev['match']])
        if inherited:
            warnings.append(f'{sid}: multiple sources inherited by {", ".join(inherited)}; specify bindings')
        for k in sorted(set(bindings)-set(mapped)):
            errors.append(f'{sid}: unknown field in bindings: {k}')
        calculations=[]
        derived=defaultdict(set)
        entries=s.get('derivations',[])
        if not isinstance(entries,list):
            errors.append(f'{sid}: derivations must be a list')
            entries=[]
        for j,d in enumerate(entries):
            derivation_count+=1
            record={'spec':d,'status':'invalid'}
            calculations.append(record)
            field=d.get('field') if isinstance(d,dict) else None
            tag=f'{sid}/derivations.{j} ({field})'
            try:
                if not isinstance(field,str) or field not in mapped:
                    raise ValueError('unknown target field')
                token,matched=verify_derivation(d,mapped[field]['evidence'],field_values[field],
                                                 evidence,record)
            except (ValueError,DecimalException) as exc:
                record['error']=str(exc)
                errors.append(f'{tag}: {exc}')
                continue
            if matched:
                record['status']='verified'
                verified_count+=1
                derived[field].add(token)
                for role in ('baseline','comparison'):
                    target=coverage[d[role]['evidence']]
                    where=dict(slide=sid,field=field)
                    if where not in target:
                        target.append(where)
            else:
                record['status']='unconfirmed_inputs'
                unknown.append(f'{tag}: inspect operands without matched quotations')
        for field,values in field_values.items():
            quotes=[evidence[i].get('quote','') for i in mapped[field]['evidence']]
            source_values=set().union(*map(measures,quotes))
            numbers=values-source_values-derived[field]
            if numbers:
                unknown.append(f'{sid}/{field}: check quantity, sign, unit or derivation {sorted(numbers)}')
            elif values:
                unknown.extend(f'{sid}/{field}: {issue}'
                               for issue in check_alignment(s,field,norm('\n'.join(quotes))))
        pages.append(dict(page=n,id=sid,title=s['title'],role=s['role'],evidence=ids,claims=mapped,
                          derivations=calculations,uncertainty=s.get('uncertainty',[])))
    for i in sorted(set(evidence)-set(reverse)):
        warnings.append(f'{i}: not used in deck')
    for src in sorted(set(documents)-used_sources):
        if documents[src].get('status') not in ('missing','failed'):
            warnings.append(f'{src}: no slide field mapped to source')
    required=c.get('required_evidence',[])
    if not isinstance(required,list) or not all(isinstance(i,str) and i for i in required):
        errors.append('required_evidence must be an array of evidence IDs')
        required=[]
    uncovered=[i for i in required if not coverage[i]]
    for i in uncovered:
        errors.append(f'{i}: required evidence needs an explicit field binding or single-evidence slide')
    qa.update(slide_count=len(ss),seconds=total,mapped_pages=len(pages),
              quote_matches=sum(e['match']=='quote_matched' for e in evidence.values()),
              derivation_count=derivation_count,verified_derivations=verified_count,
              required_evidence_missing=uncovered,
              evidence_count=len(evidence))
    return qa,dict(pages=pages,evidence=evidence,reverse=reverse,
                   required_evidence={i:coverage[i] for i in required}),rows


def save_csv(path,rows):
    with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow('page slide field claim evidence source physical_page locator kind condition quote match'.split())
        for row in rows:
            w.writerow(["'"+str(x) if str(x).lstrip().startswith(('=','+','-','@')) else x for x in row])
