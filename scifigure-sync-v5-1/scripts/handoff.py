"""One serializer/reader for native and figure-keyed files; inspect the actual delivery."""
import json
from collections import Counter
from types import SimpleNamespace
import contract
from common import inside, need, read, sha, write
from provenance import locators, check_links

def same(a,b):
    return json.dumps(a,sort_keys=True,allow_nan=False)==json.dumps(b,sort_keys=True,allow_nan=False)

def digest(data):
    return sha(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode())

def fingerprint(book):
    # Pin the reusable recipe independently of current panel positions and filenames.
    data={k:book[k] for k in ('assets','style','protocol','checks')}
    return digest(data)

def unpack(doc):
    need(isinstance(doc,dict),'mapping must be an object')
    if doc.get('format')=='series/5':
        return doc
    embeds=[r['_series'] for r in doc.values() if isinstance(r,dict) and '_series' in r]
    need(len(embeds)==1,'expected native mapping or a single _series object inside a panel')
    book=embeds[0]
    need(book.get('format')=='series/5' and set(doc)==set(book['panels']),'panel keys differ from embedded mapping')
    for fid,panel in book['panels'].items():
        need(all(k in doc[fid] and same(doc[fid][k],v) for k,v in panel.items()),'projected data changed for '+fid)
    return book

def views(book,dest):
    if not dest.get('by_panel'):
        need(not dest.get('mapping_fields') and not dest.get('style_fields'),'custom per-panel fields require by_panel')
        return book,book['style']
    def merge(k,field,data):
        extra=dest.get(field,{}).get(k,{})
        need(isinstance(extra,dict) and '_series' not in extra and not set(data)&set(extra),'reserved fields in '+field)
        return {**data,**extra}
    panels=book['panels']
    for field in ('mapping_fields','style_fields'):
        need(set(dest.get(field,{}))<=set(panels),'unknown figure in '+field)
    mapping={k:merge(k,'mapping_fields',v) for k,v in panels.items()}
    styles={k:merge(k,'style_fields',book['style']) for k in panels}
    mapping[next(iter(mapping))]['_series']=book
    return mapping,styles

def describe(a,fig,ops):
    """Bind input and output separately. No scan-only ID is exported as an input URI."""
    rows={}
    original=fig.get('source')
    ix={}
    if original and original.lower().endswith('.svg') and not (ops.get('base') or ops.get('direct') or ops.get('retain')):
        ix=locators(inside(a.root,original).read_bytes())
    for category in ('objects','labels','edges'):
        for item in fig.get(category,[]):
            ident=item['id']
            key=item.get('target',ident)
            row={'kind':category[:-1],**{k:item[k] for k in ('class','state','role','text','from','to') if k in item}}
            if key in ix:
                row.update(source_file=original,locator=ix[key])
            if fig.get('svg') and not ops.get('retain'):
                row['output_id']=key
            rows[ident]=row
    return rows

def inspect_files(a,out,doc,style,previous=None):
    from draw import parse
    book=unpack(doc)
    need(type(book['case_id']) is type(a.case['case_id']) and book['case_id']==a.case['case_id'],'wrong configuration case_id')
    need(book.get('panels'),'empty panel set')
    if style is not None:
        if doc is book:
            need(same(style,book['style']),'style files disagree')
        else:
            need(set(style)==set(book['panels']) and all(
                all(k in v and same(v[k],x) for k,x in book['style'].items()) for v in style.values()),'panel style drift')
    if previous:
        prior=unpack(read(previous))
        for k in ('style','protocol','checks'):
            need(book[k]==prior[k],'changed previous '+k)
        for k,v in prior['assets'].items():
            need(book['assets'].get(k)==v,'previous asset changed '+k)
    index={}
    for k,panel in book['panels'].items():
        need(panel.get('files'),'no delivered figure '+k)
        counts=panel['counts']
        instances=panel['instances']
        need(all(type(n) is int and n>=0 for n in counts.values()) and
             {key:n for key,n in counts.items() if n}==Counter(o['key'] for o in instances) and
             len({o['id'] for o in instances})==len(instances),'invalid instance counts '+k)
        ids={}
        for ext,file in panel['files'].items():
            raw=inside(out,file['name']).read_bytes()
            need(raw and sha(raw)==file['sha256'],'figure bytes changed '+file['name'])
            if ext=='svg':
                ids={e.get('id'):e.get('data-v5-id') for e in parse(raw).iter() if e.get('id')}
        for name,row in panel.get('elements',{}).items():
            if 'output_id' in row:
                need(ids.get(row['output_id'])==name,'unresolved output id '+name)
            if 'locator' in row:
                file=row['source_file']
                if file not in index:
                    index[file]=locators(inside(a.root,file).read_bytes())
                loc=row['locator']
                target=loc.get('id',loc.get('scan_id'))
                need(same(index[file].get(target),loc) and target==row.get('output_id',target),
                     'source locator mismatch '+name)
        for instance in panel['instances']:
            if instance.get('sha256') is not None:
                need(book['assets'][instance['key']]['sha256']==instance['sha256'],'instance source mismatch')
    check_links(doc,a.root,out)
    if style is not None:
        check_links(style,a.root,out)
    return book

def seal(a):
    """Use only the delivered files, original contract and optionally prior mapping. No draft reload."""
    from series import library
    f=a.work/'fact_sheet.json'
    hints=read(f) if f.is_file() else {}
    dest=hints.get('delivery',{})
    mp=a.mapping or dest.get('mapping','mapping.json')
    sp=a.style or dest.get('style')
    if not sp and (a.out/'style.json').is_file():
        sp='style.json'
    mapping=inside(a.out,mp)
    doc=read(mapping)
    style=read(inside(a.out,sp)) if sp and sp!=mp else None
    record=a.out/'result.json'
    original=read(record)
    result=contract.bind(original,a.case)
    facts={'case_id':a.case['case_id'], 'required':hints.get('required'), 'nonpaths':hints.get('nonpaths',[])}
    notes=contract.check(a.out,a.case,facts,result)
    need(not any(n.startswith(('unavailable:','schema not resolved:')) for n in notes),'unverified schema: '+str(notes))
    book=inspect_files(a,a.out,doc,style,a.previous)
    need(book.get('result_sha256')==digest(result),'result fields or path bindings changed since build')
    if book.get('style_sha256'):
        need(style is not None and book['style_sha256']==digest(style),'different or missing companion style')
    if hints.get('figures') and 'mapping' in dest:
        expected_map,expected_style=views(book,dest)
        need(same(expected_map,doc) and (style is None or same(expected_style,style)),'projection differs from delivery')
        expected=hints['figures']
        need(set(book['panels'])=={f['id'] for f in expected},'final panel set differs')
        options=a.work/'reuse_spec.json'
        ops=read(options).get('panels',{}) if options.is_file() else {}
        for fig in expected:
            fid=fig['id']
            panel=book['panels'][fid]
            need(same(panel['counts'],fig['counts']) and
                 same(panel.get('elements'),describe(a,fig,ops.get(fid,{}))),'source or element mismatch '+fid)
            need({k:v['name'] for k,v in panel['files'].items()}==
                 {k:fig[k] for k in ('svg','png') if fig.get(k)},'wrong panel files '+fid)
        if dest.get('result') is not None:
            need(same(contract.bind(dest['result'],a.case),result),'final result differs from checklist')
    # Exercise the very importer that a fresh session will call, without input assets or work files.
    _,assets,_=library(SimpleNamespace(previous=mapping,case={'case_id':'reopen'}),{})
    permitted={'result.json',mp,*([sp] if sp else []),*dest.get('extras',{})}
    permitted.update(v['name'] for p in book['panels'].values() for v in p['files'].values())
    paths=list(a.out.rglob('*'))
    need(not any(x.is_symlink() for x in paths),'linked output')
    actual={p.relative_to(a.out).as_posix() for p in paths if p.is_file()}
    need(actual==permitted,'unexpected or missing output '+str(actual^permitted))
    if 'case_id' not in original:
        write(record,result)
    need(read(record)==result,'result changed while checking')
    contract.check(a.out,a.case,facts)
    return {'status':'review' if notes else 'checked','review':notes,'case_id_added':'case_id' not in original,
            'case_id':book['case_id'],'restored_assets':sorted(assets),'panels':list(book['panels']),
            'files':{p:sha(inside(a.out,p).read_bytes()) for p in sorted(actual)}}
