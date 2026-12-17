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
    r'(?:[kMGTcmμunp]?)(?:Hz|Pa|W|V|J|A|mol|g|m[23]?|s|L|B|b|F|N|K|Ω|eV|h|l|dB|bps|M|Da|Ah|Wh)'
    r'(?:/[a-zA-Zμ]+[23]?)?(?![A-Za-z])|(?:min|hr|fps|rpm)(?![A-Za-z])|'
    r'纳秒|微秒|毫秒|秒|分钟|小时|天|周|个月|年|摄氏度|千克|公斤|毫克|微克|克|'
    r'千米|公里|厘米|毫米|微米|纳米|米|毫升|升|千瓦|瓦|倍|个|例|组|人|次|项|名|种|条|份)'
)
SCALAR = r'(?:[+\-]\s*)?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
NUMBER = re.compile(r'(?:(?:[<>]=?|[≤≥±])\s*|(?<![A-Za-z0-9_.]))('+SCALAR+r')(?:\s*('+UNIT+r'))?')
REF = re.compile(r'(?i)(图|表|(?<![方模形样格正算])式|(?<![a-z])(?:fig(?:ure)?s?|tab(?:le)?s?|eq(?:uation)?s?))\.?\s*\(?'
                 r'(s?\d+(?:[.\-]\d+)*)(?:(?:\s*\()?([a-z])(?![a-z])\)?)?')


def norm(t):
    # Preserve the exponent before NFKC turns superscript digits into adjacent digits.
    t=re.sub(r'(?<=\d)([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)', r'^\1', str(t))
    return unicodedata.normalize('NFKC',t).replace('−','-').replace('\u00ad','')


def compact(t):
    return re.sub(r'\s+', '', norm(t))


def measures(t, default_unit=''):
    """A figure/table identifier is never itself a measured quantity."""
    text=REF.sub(' ',norm(t))
    text=re.sub(r'(\d(?:[\d.]*\d)?)\s*[×·x]\s*10\s*\^\s*([+-]?\d+)',r'\1e\2',text)
    text=re.sub(r'(?<![\d.])10\s*\^\s*([+-]?\d+)',r'1e\1',text)
    return {compact(x.group())+('' if x[2] else default_unit) for x in NUMBER.finditer(text)}


def refs(t):
    text=norm(t).lower()
    for match in REF.finditer(text):
        kind,n,p=match.groups('')
        category='fig' if kind.startswith(('f','图')) else 'tab' if kind.startswith(('t','表')) else 'eq'
        yield category,n,p
        # The same panel prefix is often elided, e.g. Fig. 2(a,b) or 图3a、b.
        if p:
            cursor=match.end()
            while True:
                tail=re.match(r'\s*(?:,|、|and|与|和|–|-)\s*\(?([a-z])(?![a-z0-9])\)?',text[cursor:])
                if not tail:
                    break
                yield category,n,tail[1]
                cursor+=tail.end()


def _cut_numeric_edge(text,q):
    """A matching number elsewhere on a page cannot repair a cut sign at this quote."""
    if not q or not (q[0].isdigit() or q[-1].isdigit()):
        return False
    pos=text.find(q)
    while pos>=0:
        end=pos+len(q)
        left=q[0].isdigit() and pos and text[pos-1] in '0123456789.+-±<>≤≥'
        right=q[-1].isdigit() and end<len(text) and (text[end].isdigit() or
            text[end] in '%‰' or (text[end]=='.' and end+1<len(text) and text[end+1].isdigit()))
        if not left and not right:
            return False
        pos=text.find(q,pos+1)
    return True


def claims(s):
    yield 'title', s.get('title','')
    for i, pt in enumerate(s.get('points',[])):
        yield f'points.{i}', pt
    for k,v in s.get('edits',{}).items():
        if isinstance(v,str):
            yield 'edits.'+k, v
        elif 'chart' in v or 'cells' in v:
            if 'chart' in v:
                parts=[(field,text) for field,text in claims({'chart':v['chart']})
                       if field.startswith('chart.')]
            else:
                parts=[(f'cells.{j}',str(item['text'])) for j,item in enumerate(v['cells'])]
            yield 'edits.'+k, ' | '.join(t for _,t in parts)
            for field,text in parts:
                yield f'edits.{k}.{field}',text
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


def _cell_info(doc,num,ref,quote):
    """Re-read labels and raw values by address, never trust plan-supplied units."""
    if __package__:
        from .sources import address_parts
    else:
        from sources import address_parts
    if not isinstance(ref,dict) or num>len(doc.get('sheets',[])):
        raise ValueError('cell_ref requires a CSV, TSV or XLSX sheet')
    sheet=doc['sheets'][num-1]
    if 'sheet' in ref and ref['sheet']!=sheet['name']:
        raise ValueError(f"expected sheet {ref['sheet']}, found {sheet['name']}")
    address=ref.get('address')
    col,row=address_parts(address)
    data=dict(sheet=sheet['name'],address=address,flags=[])
    for key in ('address','header','label'):
        if key not in ref:
            if key+'_text' in ref:
                raise ValueError(f'{key}_text requires {key}')
            continue
        pos=ref[key]
        i,j=address_parts(pos)
        if key=='header' and (i!=col or j==row):
            raise ValueError('header must belong to the value column on a different row')
        if key=='label' and (i==col or j!=row):
            raise ValueError('label must belong to the value row in a different column')
        raw=sheet['cells'].get(pos,'')
        if not raw.strip():
            raise ValueError(f'missing value at {pos}')
        if (key=='address' and quote!=raw) or (key+'_text' in ref and ref[key+'_text']!=raw):
            raise ValueError(f'cell mismatch at {pos}: source has {raw!r}')
        if pos in sheet.get('flags',{}):
            data['flags'].append(f"{pos}: {sheet['flags'][pos]}")
        data[key+'_text']=raw
    fmt=sheet.get('formats',{}).get(address,'')
    unit=header_unit(data.get('header_text',''))
    token=quote.strip()
    if fmt.endswith('%') and not data['flags']:
        number=Decimal(token)
        places=len(fmt.split('.')[1][:-1]) if '.' in fmt else 0
        with localcontext() as ctx:
            ctx.prec=max(30,len(number.as_tuple().digits)+4)
            exact=number*100
            shown=exact.quantize(Decimal(1).scaleb(-places))
        if shown!=exact:
            data['flags'].append(f'{address}: displayed percentage rounds the stored value')
        if unit and unit!='%':
            data['flags'].append(f'{address}: percentage formatting conflicts with {unit}')
        token=f'{shown}%'
    data.update(format=fmt,unit=unit,tokens=sorted(measures(token,unit)))
    return data


def cell_tokens(entry,fragment):
    if entry.get('cell') and fragment==entry['quote']:
        return set(entry['cell']['tokens'])
    return set()


def _values(entry):
    quote=entry.get('quote','')
    return cell_tokens(entry,quote) if 'cell' in entry else measures(quote)


def _edit(s,field):
    if field.startswith('edits.'):
        key=field[6:]
        if key in s['edits']:
            return s['edits'][key], ''
        for prefix in sorted(s['edits'],key=len,reverse=True):
            if key.startswith(prefix+'.'):
                return s['edits'][prefix],key[len(prefix)+1:]
    return None,''


def grid_alignment(s,field,entries):
    """Compare axis labels even when all values occur somewhere in the bound cells."""
    cells=[e['cell'] for e in entries if e.get('cell')]
    if not cells:
        return
    edit,subfield=_edit(s,field)
    if isinstance(edit,dict) and subfield.startswith('chart.'):
        s,field=edit,subfield
    if field.startswith('table.') and field!='table.0':
        row=s['table'][int(field.split('.')[1])]
        targets=[(row[0],head,value,header_unit(head)) for j,(head,value) in enumerate(zip(s['table'][0],row))
                 if j or not any(c.get('label_text')==str(value) for c in cells)]
    elif re.fullmatch(r'chart\.\d+',field):
        series=s['chart']['series'][int(field.split('.')[1])]
        targets=[(label,series['name'],value,header_unit(s['chart'].get('unit','')))
                 for label,value in zip(s['chart']['categories'],series['values'])]
    else:
        return
    def name(value):
        if header_unit(value):
            return compact(re.sub(r'\s*[\[(][^\[\]()]*[\])]$','',norm(value)))
        return compact(value)
    pairs=defaultdict(list)
    axes=defaultdict(list)
    for pos,item in enumerate(cells):
        row,col=name(item.get('label_text','')),name(item.get('header_text',''))
        if row and col:
            pairs[tuple(sorted([row,col]))].append(pos)
        for axis in {row,col}-{''}:
            axes[axis].append(pos)
    for label,head,value,unit in targets:
        tokens=measures(value,unit)
        if not tokens:
            continue
        a,b=name(label),name(head)
        candidates=pairs.get(tuple(sorted([a,b])))
        if not candidates and max(len(axes[a]),len(axes[b]))<=1:
            candidates=list(set(axes[a]+axes[b]))
        if candidates and len(candidates)==1:
            expected=cells[candidates[0]]
            if not tokens.issubset(expected['tokens']):
                yield (f"check cell alignment for {label}/{head}: {value} differs from "
                       f"{expected['sheet']}!{expected['address']} {expected['tokens']}")


def claim_values(s,field,v):
    edit,subfield=_edit(s,field)
    if isinstance(edit,dict) and ('chart' in edit or 'cells' in edit):
        return claim_values(edit,subfield,v) if subfield else set()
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
    edit,subfield=_edit(s,field)
    if isinstance(edit,dict) and subfield.startswith('chart.'):
        s,field=edit,subfield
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
        if token not in _values(ev):
            raise ValueError(f'{role} {token} absent from {eid} quote')
        inputs.append((number,unit,eid))
    (a,ua,ia),(b,ub,ib)=inputs
    if ia==ib:
        raise ValueError('baseline and comparison need distinct evidence IDs')
    if evidence[ia].get('cell') and evidence[ib].get('cell'):
        coords={(evidence[i].get('sha256') or evidence[i]['source'],evidence[i]['page'],
                 evidence[i]['cell']['address']) for i in (ia,ib)}
        if len(coords)==1:
            raise ValueError('baseline and comparison refer to the same source cell')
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
    page_values,normalized={},{}
    derivation_count=verified_count=0
    qa=dict(errors=errors,warnings=warnings,unverified=unknown,missing=missing)
    if type(plan.get('case_id')) not in (str,int) or not str(plan['case_id']).strip():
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
        details={}
        if not loc or not ev.get('kind'):
            errors.append(f'{eid}: specify exact locator and evidence kind')
        if src not in documents:
            missing.append(src)
            errors.append(f'{eid}: source not declared')
        elif type(num) is not int or num<1 or (pp and num>len(pp)):
            errors.append(f'{eid}: invalid physical page {num} of {len(pp)}')
        elif not pp:
            unknown.append(f'{eid}: page text unavailable')
        elif 'cell_ref' in ev:
            try:
                cell=_cell_info(d,num,ev['cell_ref'],quote)
                display=re.search(r'!\$?([A-Za-z]{1,3})\$?(\d+)',loc)
                if display and display[1].upper()+display[2]!=cell['address']:
                    raise ValueError(f"locator conflicts with {cell['address']}")
                details['cell']=cell
                if cell['flags']:
                    unknown.extend(f'{eid}: {x}' for x in cell['flags'])
                else:
                    status='quote_matched'
            except (ValueError,DecimalException) as exc:
                errors.append(f'{eid}: cell_ref: {exc}')
        else:
            text=pp[num-1]
            q=compact(quote)
            if (src,num) not in normalized:
                normalized[src,num]=compact(text)
            if ev.get('visual_check'):
                status='visual_attestation'
                warnings.append(f'{eid}: verify image transcription against original crop')
            elif not q or q not in normalized[src,num]:
                alt=[i+1 for i,v in enumerate(pp) if q and q in compact(v)][:4]
                errors.append(f'{eid}: quote mismatch on p{num}, other hits {alt}')
            else:
                status='quote_matched'
                # A literal substring can still truncate a sign, digit or unit.
                if (src,num) not in page_values:
                    page_values[src,num]=measures(text)
                quoted=measures(quote)
                truncated=quoted-page_values[src,num]
                if truncated or (quoted and _cut_numeric_edge(normalized[src,num],q)):
                    status='unconfirmed'
                    unknown.append(f'{eid}: inspect quote boundaries for {sorted(truncated or quoted)}')
                if len(q)<6:
                    warnings.append(f'{eid}: short quote, include comparison and conditions')
            for kind,n,panel in refs(loc):
                found=list(refs(text))
                if not any(k==kind and i==n for k,i,_ in found):
                    unknown.append(f'{eid}: {kind} {n} label not found on page {num}')
                elif panel and (kind,n,panel) not in found:
                    warnings.append(f'{eid}: inspect panel {panel} visually')
        evidence[eid]={**{k:v for k,v in ev.items() if k!='cell'},**details,
                       'match':status,'sha256':d.get('sha256')}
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
        if not notes and c.get('notes',True) and not (s.get('original') and s.get('preserve_notes')):
            errors.append(f'{sid}: missing talk cue')
        elif notes and notes in compact(s['title']+' '.join(s.get('points',[]))):
            warnings.append(f'{sid}: cue repeats slide copy')
        if not s.get('seconds',0)>0:
            warnings.append(f'{sid}: missing duration')
        if n<len(ss) and not s.get('transition'):
            warnings.append(f'{sid}: missing link to next claim')
        if sum(bool(s.get(k)) for k in ['image','chart','table','flow'])>1:
            errors.append(f'{sid}: only one primary visual per page')
        for obj in [s,*s.get('edits',{}).values()]:
            if isinstance(obj,dict) and obj.get('chart'):
                chart=obj['chart']
                labels=[*chart.get('categories',[]),*(x['name'] for x in chart.get('series',[]))]
                if any(str(x).strip().startswith(('=','{=')) for x in labels):
                    errors.append(f'{sid}: keep formula-like labels in a plain text table')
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
        recognized=set()
        field_values={}
        inherited=[]
        for field, v in claims(s):
            recognized.add(field)
            picture=s.get(field) if field in ('image','image2') else None
            edit,subfield=_edit(s,field)
            if isinstance(edit,dict) and edit.get('image'):
                picture=edit
            default=[picture['evidence']] if picture and picture.get('evidence') else ids
            if subfield:
                default=bindings.get(field[:-len(subfield)-1],default)
            links=bindings.get(field,default)
            if not links or not isinstance(links,list) or any(i not in ids for i in links):
                absent=[i for i in links if i not in ids] if isinstance(links,list) else []
                detail=f'not in this slide evidence: {absent}' if absent else 'expected nonempty list'
                errors.append(f'{sid}/{field}: unresolved binding {links}, {detail}')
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
            explicit=(field in bindings or picture or len(ids)==1 or
                      (subfield and field[:-len(subfield)-1] in bindings))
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
        for k in sorted(set(bindings)-recognized):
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
            entries=[evidence[i] for i in mapped[field]['evidence']]
            quotes=[item.get('quote','') for item in entries]
            source_values=set().union(*map(_values,entries))
            if field.startswith(('table.','chart.')) or '.chart.' in field:
                for item in entries:
                    for key in ['header_text','label_text']:
                        source_values.update(measures(item.get('cell',{}).get(key,'')))
            numbers=values-source_values-derived[field]
            if numbers:
                unknown.append(f'{sid}/{field}: check quantity, sign, unit or derivation {sorted(numbers)}')
            elif values:
                if not all('cell' in e for e in entries):
                    unknown.extend(f'{sid}/{field}: {issue}'
                                   for issue in check_alignment(s,field,norm(' | '.join(quotes))))
                unknown.extend(f'{sid}/{field}: {issue}' for issue in grid_alignment(s,field,entries))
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
              cell_refs=sum('cell_ref' in e for e in evidence.values()),
              verified_cells=sum('cell' in e and e['match']=='quote_matched' for e in evidence.values()),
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
