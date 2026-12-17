"""Inventory supplied material without inferring scientific truth from file names."""
from pathlib import Path
import json, platform, shutil, sys, importlib.metadata, hashlib, os
from office import Package, sha
import sources

def read(p):
    return json.loads(Path(p).read_text('utf-8-sig'))

def dump(path,d):
    path=Path(path);path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False,default=str)+'\n','utf8')
    tmp.replace(path)

def environment():
    deps={}
    for mod in ('lxml','Pillow','CairoSVG','PyMuPDF','pywin32','jsonschema'):
        try:deps[mod]=importlib.metadata.version(mod)
        except importlib.metadata.PackageNotFoundError:deps[mod]=None
    return dict(python=sys.version.split()[0],platform=platform.system(),versions=deps,
        tools={t:shutil.which(t) for t in ('soffice','libreoffice','pdftoppm','pdftotext','pdffonts','fc-list','tesseract')})

def fields(contract):
    """Recover declared keys from several contract conventions; preserve original separately."""
    if isinstance(contract,list):
        return [k if isinstance(k,str) else k.get('name',k.get('key',k.get('field'))) for k in contract if isinstance(k,(str,dict))]
    if not isinstance(contract,dict):return []
    keys=[]
    for k in ('properties','required_fields','fields','required','result_fields'):
        if isinstance(contract.get(k),dict):keys+=list(contract[k])
        elif isinstance(contract.get(k),list):keys+=fields(contract[k])
    if keys:return list(dict.fromkeys(x for x in keys if x))
    for k in ('result.json','result','schema','json_schema','result_schema'):
        if k in contract:return fields(contract[k])
    return [k for k in contract if k not in ('type','description','instructions','format','artifacts','files','required_files','additionalProperties','$schema','examples')]

def discover(case_path,work):
    case=read(case_path)
    work.mkdir(exist_ok=True,parents=True)
    root=case_path.parent
    index=dict(environment=environment(),case_id=case.get('case_id'),files=[],output_contract=case.get('output_contract',{}))
    available={};decks=[];starter=[]
    for i,f in enumerate(sorted(root.rglob('*')),1):
        if f.is_symlink() or not f.is_file() or work in f.parents or any(p.startswith('.') for p in f.relative_to(root).parts):continue
        rec=dict(file=f.relative_to(root).as_posix(),size=f.stat().st_size,sha256=sha(f.read_bytes()))
        index['files'].append(rec)
        key='S'+str(i);suffix=f.suffix.lower()
        if suffix in ('.pptx','.potx'):
            try:
                pkg=Package(f); inv=pkg.inventory()
                dump(work/(key+'-office.json'),inv)
                rec.update(inventory=key+'-office.json',slides=len(inv['slides']),layouts=[(l['master'],l['layout'],l['name']) for l in pkg.layouts])
                decks.append(str(f))
                if len(inv['slides']) and any(k in f.stem.lower() for k in ['start','source','draft','原稿','起始']):starter.append(str(f))
            except Exception as e:rec['office_error']=str(e)
        if suffix in ('.png','.jpg','.jpeg','.svg','.tif','.webp'):continue
        try:
            pages=sources.extract(f,work/key)
            if pages:
                available[key]=str(f)
                for j,t in enumerate(pages,1):
                    (work/key/f'{j:04d}.txt').write_text(t,'utf8')
                rec.update(source=key,pages=len(pages),first_chars=pages[0][:130],empty=[j for j,t in enumerate(pages,1) if not t.strip()])
        except Exception as e:rec['extraction_error']=str(e)
    templates=[p for p in decks if p not in starter]
    plan=dict(case_id=case.get('case_id'),case_file=str(case_path),template=templates[0] if len(templates)==1 else '',sources=available,source_review={},
        constraints={},summary='',requirements=[],evidence=[],slides=[],uncertainty=[],changes=[],
        result_fields={k:None for k in fields(index['output_contract']) if k})
    if len(starter)==1:plan['starter']=starter[0]
    dump(work/'inventory.json',index);dump(work/'skeleton.json',plan)
    return dict(files=len(index['files']),office_files=decks,sources=list(available),index=str(work/'inventory.json'),plan=str(work/'skeleton.json'))

def corpus(plan,root,work):
    hashes={};texts={};issues=[]
    files=dict(plan.get('sources',{}))
    for k in ['template','starter','case_file']:
        if plan.get(k):files['@'+k]=plan[k]
    for page in plan['slides']:
        for item in page.get('figures',[]):
            if item.get('path'):files['@asset/'+item['path']]=item['path']
    for i,(key,path) in enumerate(files.items()):
        try:
            p=root/path
            digest=sha(p.read_bytes())
            hashes[key]=dict(path=path,sha256=digest)
            if key not in plan['sources']:continue
            cache=work/'cache'/digest
            if (cache/'pages.json').exists():texts[key]=read(cache/'pages.json')
            else:
                texts[key]=sources.extract(p,cache)
                dump(cache/'pages.json',texts[key])
            hashes[key]['pages']=len(texts[key])
        except Exception as e:
            issues.append(dict(page=0,level='FAIL',code='MISSING_INPUT' if isinstance(e,FileNotFoundError) else 'EXTRACTION_ERROR',detail=f'{key}: {e}'))
    return texts,hashes,issues
